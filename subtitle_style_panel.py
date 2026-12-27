"""DM Tun VN • Streamlined Subtitle & Text Panel (Left Panel).
- Clean, compact layout synced with ThemeManager
- Dual unlocked S1 (Original) + S2 (Translated) live editors
- Single A–Z 'FONT CHỮ' selector with Search, real-typeface dropdown, + Thêm font & ↻ Làm mới
  (NO Font Favorites, NO Stars, NO Bold Font Pack cards)
- Direct Row-Count (Auto / 1–5), Box Width, Alignment, Colors, Outline/Shadow/BG, Position/Rotation, Effects & Scope Sync."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, filedialog as fd, messagebox as mb, ttk

import font_manager
import lettering as L
from studio_core import TEXT, subtitles

STYLE_SYNC_PREFS_PATH = Path.home() / '.dm_editor' / 'style_sync_prefs.json'

SYNCABLE_STYLE_KEYS = frozenset({
    'font', 'size', 'color', 'edge', 'outline', 'shadow',
    'bold', 'italic', 'underline', 'strikeout', 'effect',
    'x', 'y', 'anchor', 'v_anchor', 'alpha', 'spacing', 'line_spacing',
    'bg_enabled', 'bg_color', 'bg_alpha', 'angle', 'scale_x', 'scale_y',
    'box_w', 'max_rows', 'wrap_mode', 'keep_ratio', 'scale_stroke', 'scale_shadow',
})

QUICK_SUBTITLE_PRESETS = [
    ('Vàng CapCut', {'font': 'Arial', 'color': '#FFE344', 'edge': '#000000', 'outline': 4, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Trắng cổ điển', {'font': 'Arial', 'color': '#FFFFFF', 'edge': '#101018', 'outline': 2, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Tĩnh'}),
    ('Hộp đen', {'font': 'Segoe UI', 'color': '#FFFFFF', 'edge': '#000000', 'outline': 0, 'shadow': 0, 'bold': True, 'italic': False, 'bg_enabled': True, 'bg_color': '#000000', 'bg_alpha': 78, 'effect': 'Tĩnh'}),
    ('Neon TikTok', {'font': 'Arial', 'color': '#00F2EA', 'edge': '#FF0050', 'outline': 3, 'shadow': 2, 'bold': True, 'italic': False, 'bg_enabled': False, 'effect': 'Phát sáng'}),
]

SCOPE_MAP = [
    ('Chỉ câu hiện tại', 'current'),
    ('Các câu đang được chọn', 'selected'),
    ('Từ câu hiện tại đến cuối Track', 'from_current'),
    ('Toàn bộ Track', 'track'),
    ('Toàn bộ phụ đề cùng nhân vật', 'same_speaker'),
]
VALID_SCOPES = {v for _lbl, v in SCOPE_MAP}


def _fmt_ms(ms):
    ms = max(0, int(ms or 0))
    s = ms // 1000
    return f'{s // 60:02d}:{s % 60:02d}.{ms % 1000 // 100}'


def load_style_scope(path=None):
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
    if not c or c.get('k') not in TEXT:
        return [], 0
    locked_tracks = set(ui.m.get('locked', []))
    if c['k'] in locked_tracks or c.get('locked'):
        return [], 1

    sc = scope or getattr(ui, 'style_scope', 'from_current')
    if sc not in VALID_SCOPES:
        sc = 'from_current'

    same_track = sorted(
        enumerate(x for x in ui.m['clips'] if x.get('k') == c['k']),
        key=lambda pair: (pair[1].get('a', 0), pair[1].get('b', 0), pair[0]),
    )
    ordered = [x for _i, x in same_track]

    if sc == 'current':
        candidates = [c]
    elif sc == 'from_current':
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
    elif sc == 'same_speaker':
        role = c.get('role', 'NV1')
        candidates = [x for x in ordered if x.get('role', 'NV1') == role]
        if all(x['id'] != c['id'] for x in candidates):
            candidates = [c] + candidates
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
    safe_changes = {k: deepcopy(v) for k, v in (changes or {}).items() if k in SYNCABLE_STYLE_KEYS}
    if not safe_changes:
        return 0, 0
    targets, skipped = resolve_style_targets(ui, c, scope=scope)
    if not targets:
        msg = 'Track hoặc câu phụ đề đang bị khóa.'
        ui.last_style_sync_msg = msg
        ui.status(msg)
        return 0, skipped

    delta_entries = []
    for x in targets:
        st = x.setdefault('style', {})
        for k, v in safe_changes.items():
            old_v = st.get(k)
            if old_v != v:
                delta_entries.append((x['id'], True, k, old_v, v))
            st[k] = deepcopy(v)
    if mark_undo and delta_entries:
        if hasattr(ui, 'mark_delta'):
            ui.mark_delta(delta_entries, group=change_key)
        else:
            ui.mark(change_key)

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
    """Streamlined 'Phụ đề & Văn bản' Panel with clean A–Z real-typeface Font Picker."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(parent, bg=p['main_panel_bg'])
        self._bg_role = 'main_panel_bg'
        self.tm.register(self, bg='main_panel_bg')

        self._open_sections = {
            'content': True,
            'font_style': True,
            'layout': True,
            'position': False,
            'effects': False,
        }
        self._font_picker_open = False
        self._font_query = ''
        self._font_page_limit = 30
        self._search_timer = None
        self._photo_refs = []

        cv = tk.Canvas(self, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(self, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        self.tm.register(cv, bg='main_panel_bg')
        self._cv = cv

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

    def _find_paired_s1_s2(self, c):
        if not c:
            return None, None
        s1_list = subtitles(self.ui.m, 'S1')
        s2_list = subtitles(self.ui.m, 'S2')
        if c['k'] == 'S2':
            s2 = c
            pair_id = c.get('pair')
            s1 = next((x for x in s1_list if pair_id and x.get('pair') == pair_id), None)
            if s1 is None:
                s1 = next((x for x in s1_list if x['a'] < c['b'] and x['b'] > c['a']), None)
            return s1, s2
        if c['k'] == 'S1':
            s1 = c
            pair_id = c.get('pair')
            s2 = next((x for x in s2_list if pair_id and x.get('pair') == pair_id), None)
            if s2 is None:
                s2 = next((x for x in s2_list if x['a'] < c['b'] and x['b'] > c['a']), None)
            return s1, s2
        return None, c

    def _toggle_section(self, key):
        self._open_sections[key] = not self._open_sections.get(key, False)
        self.render()

    def _section_frame(self, parent, key, title):
        p = self.tm.colors
        is_open = self._open_sections.get(key, False)
        wrap = tk.Frame(parent, bg=p['secondary_panel_bg'], highlightthickness=1, highlightbackground=p['border_secondary'])
        wrap.pack(fill='x', pady=(0, 6))
        hdr = tk.Frame(wrap, bg=p['secondary_panel_bg'], cursor='hand2')
        hdr.pack(fill='x', padx=8, pady=5)
        arrow = '▾' if is_open else '▸'
        lbl = tk.Label(hdr, text=f'{arrow}  {title}', bg=p['secondary_panel_bg'],
                       fg=p['accent'] if is_open else p['text_primary'],
                       font=('Segoe UI Semibold', -11), anchor='w', cursor='hand2')
        lbl.pack(side='left', fill='x', expand=True)
        hdr.bind('<Button-1>', lambda _e, k=key: self._toggle_section(k))
        lbl.bind('<Button-1>', lambda _e, k=key: self._toggle_section(k))
        if not is_open:
            return None
        body = tk.Frame(wrap, bg=p['secondary_panel_bg'], padx=8, pady=4)
        body.pack(fill='x', pady=(0, 4))
        return body

    def sync_from_selection(self):
        self.render()

    def render(self):
        y_prev = self._cv.yview()[0] if hasattr(self, '_cv') else 0.0
        for w in self.inner.winfo_children():
            w.destroy()
        self._photo_refs = []
        p = self.tm.colors
        f = self.inner
        c = self._active_sub()

        # ---------- HEADER & QUICK BAR ----------
        tk.Label(f, text='Phụ đề & Văn bản', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 5))

        qbar = tk.Frame(f, bg=p['main_panel_bg'])
        qbar.pack(fill='x', pady=(0, 6))
        for lbl, fn, accent_b in [
            ('Phụ đề', lambda: (self.ui.add('S2'), self.render()), False),
            ('Văn bản', lambda: (self.ui.add('T1'), self.render()), False),
            ('Dịch', lambda: self.ui.tl_actions.open_translate_subtitle_dialog(c), False),
            ('STT', lambda: self.ui.tl_actions.open_stt_dialog(None), True),
        ]:
            tk.Button(
                qbar, text=lbl, command=fn,
                bg=p['accent'] if accent_b else p['card_bg'],
                fg=p['active_button_text'] if accent_b else p['text_primary'],
                bd=0, padx=6, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', fill='x', expand=True, padx=(0, 3))

        # ---------- 01. NỘI DUNG PHỤ ĐỀ (§04) ----------
        b_cnt = self._section_frame(f, 'content', '01. Nội dung phụ đề')
        if b_cnt is not None:
            if not c:
                tk.Label(b_cnt, text='Chọn hoặc thêm phụ đề để chỉnh sửa trực tiếp.',
                         bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(anchor='w', pady=4)
            else:
                s1_clip, s2_clip = self._find_paired_s1_s2(c)
                same_t = subtitles(self.ui.m, c['k'])
                cue_idx = next((i + 1 for i, x in enumerate(same_t) if x['id'] == c['id']), 1)
                dur_s = max(0.0, (c['b'] - c['a']) / 1000.0)
                meta = f"Câu #{cue_idx}  •  {c.get('role', 'NV1')}  •  {_fmt_ms(c['a'])} → {_fmt_ms(c['b'])} ({dur_s:.1f}s)"
                tk.Label(b_cnt, text=meta, bg=p['secondary_panel_bg'], fg=p['text_muted'],
                         font=('Segoe UI', -10), anchor='w').pack(fill='x', pady=(0, 4))

                if s1_clip is not None:
                    tk.Label(b_cnt, text='Phụ đề gốc (S1):', bg=p['secondary_panel_bg'],
                             fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w')
                    t_s1 = tk.Text(b_cnt, height=2, bg=p['input_bg'], fg=p['text_primary'],
                                   insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                                   highlightbackground=p['input_border'], padx=6, pady=4, wrap='word', font=('Segoe UI', -11))
                    t_s1.pack(fill='x', pady=(2, 5))
                    t_s1.insert('1.0', s1_clip.get('text', ''))
                    t_s1.edit_modified(False)
                    self._txt_s1 = t_s1

                    def _on_s1(_e=None, cl=s1_clip, w=t_s1):
                        if w.edit_modified():
                            w.edit_modified(False)
                            self.ui.edit(cl, 'text', w.get('1.0', 'end-1c'))
                            self.ui.form()
                    t_s1.bind('<<Modified>>', _on_s1)

                target_edit = s2_clip or c
                lbl_main = 'Phụ đề dịch (S2):' if target_edit['k'] == 'S2' else f"Nội dung ({target_edit['k']}):"
                tk.Label(b_cnt, text=lbl_main, bg=p['secondary_panel_bg'],
                         fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w')
                t_s2 = tk.Text(b_cnt, height=2, bg=p['input_bg'], fg=p['text_primary'],
                               insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                               highlightbackground=p['focus_border'], padx=6, pady=4, wrap='word', font=('Segoe UI', -11))
                t_s2.pack(fill='x', pady=(2, 2))
                t_s2.insert('1.0', target_edit.get('text', ''))
                t_s2.edit_modified(False)
                self._txt_s2 = t_s2

                def _on_s2(_e=None, cl=target_edit, w=t_s2):
                    if w.edit_modified():
                        w.edit_modified(False)
                        self.ui.edit(cl, 'text', w.get('1.0', 'end-1c'))
                        self.ui.form()
                t_s2.bind('<<Modified>>', _on_s2)

        # ---------- 02. PHẠM VI ÁP DỤNG ----------
        srow = tk.Frame(f, bg=p['main_panel_bg'])
        srow.pack(fill='x', pady=(0, 2))
        tk.Label(srow, text='Áp dụng cho:', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10)).pack(side='left')
        rev_scope = {v: lbl for lbl, v in SCOPE_MAP}
        self._v_scope = tk.StringVar(
            value=rev_scope.get(getattr(self.ui, 'style_scope', 'from_current'), 'Từ câu hiện tại đến cuối Track')
        )
        sc_cb = ttk.Combobox(srow, textvariable=self._v_scope, values=[x[0] for x in SCOPE_MAP], state='readonly', width=22)
        sc_cb.pack(side='right', fill='x', expand=True, padx=(4, 0))

        def _on_scope(_e=None):
            sc = dict(SCOPE_MAP)[self._v_scope.get()]
            self.ui.set_style_scope(sc)
            self.render()
        sc_cb.bind('<<ComboboxSelected>>', _on_scope)

        tgt_list, _sk = resolve_style_targets(self.ui, c) if c else ([], 0)
        scope_msg = getattr(self.ui, 'last_style_sync_msg', '') or (
            f'Đang áp dụng định dạng cho {len(tgt_list)} câu phụ đề' if c else 'Chưa có câu phụ đề nào'
        )
        self.sync_status_lbl = tk.Label(
            f, text=scope_msg, bg=p['main_panel_bg'], fg=p.get('status_ok', p['accent']),
            font=('Segoe UI', -10), anchor='w', wraplength=240, justify='left',
        )
        self.sync_status_lbl.pack(fill='x', pady=(0, 6))

        if not c:
            return

        st = c['style']
        cur_font = st.get('font', 'Arial')

        # ---------- 03. FONT CHỮ, KIỂU CHỮ, KÍCH THƯỚC & MÀU SẮC (§03–§04) ----------
        b_fs = self._section_frame(f, 'font_style', '02. Font chữ, Kích thước & Màu sắc')
        if b_fs is not None:
            # Clean single FONT CHỮ selector + Add + Refresh (NO stars, NO favorites, NO bold pack!)
            fbar = tk.Frame(b_fs, bg=p['secondary_panel_bg'])
            fbar.pack(fill='x', pady=(0, 5))
            sel_btn = tk.Button(
                fbar, text=f"{cur_font}   {'▴' if self._font_picker_open else '▾'}",
                command=self._toggle_font_picker, anchor='w',
                bg=p['input_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
                bd=0, highlightthickness=1, highlightbackground=p['input_border'],
                padx=8, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11),
            )
            sel_btn.pack(side='left', fill='x', expand=True)
            tk.Button(
                fbar, text='+', command=self._import_font_file,
                bg=p['card_bg'], fg=p['accent'], activebackground=p['hover_bg'],
                bd=0, padx=7, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11),
            ).pack(side='left', padx=(4, 0))
            tk.Button(
                fbar, text='↻', command=self._refresh_font_list,
                bg=p['card_bg'], fg=p['text_secondary'], activebackground=p['hover_bg'],
                bd=0, padx=7, pady=5, cursor='hand2', font=('Segoe UI', -11),
            ).pack(side='left', padx=(3, 0))

            if self._font_picker_open:
                self._build_clean_font_dropdown(b_fs, c, cur_font)

            # Style toggles: B / I / U / S
            r_sty = tk.Frame(b_fs, bg=p['secondary_panel_bg'])
            r_sty.pack(fill='x', pady=(2, 4))
            tk.Label(r_sty, text='Kiểu chữ:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
            for key, lbl, fnt in [
                ('bold', 'B', ('Segoe UI', -10, 'bold')),
                ('italic', 'I', ('Segoe UI', -10, 'italic')),
                ('underline', 'U', ('Segoe UI', -10, 'underline')),
                ('strikeout', 'S', ('Segoe UI', -10, 'overstrike')),
            ]:
                active = bool(st.get(key))
                tk.Button(
                    r_sty, text=lbl,
                    command=lambda k0=key: (self.ui.edit(c, k0, not st.get(k0), style=True), self.render(), self.ui.inspector()),
                    bg=p['accent'] if active else p['card_bg'],
                    fg=p['active_button_text'] if active else p['text_primary'],
                    bd=0, width=3, pady=3, cursor='hand2', font=fnt,
                ).pack(side='left', padx=(0, 3))

            # Size row
            sz_row = tk.Frame(b_fs, bg=p['secondary_panel_bg'])
            sz_row.pack(fill='x', pady=3)
            tk.Label(sz_row, text='Cỡ chữ:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            self._v_size = tk.IntVar(value=int(st.get('size', 40)))

            def set_sz(val):
                v = max(8, min(240, int(val)))
                self._v_size.set(v)
                self.ui.edit(c, 'size', v, style=True)

            tk.Button(sz_row, text='−', command=lambda: set_sz(self._v_size.get() - 2), bg=p['card_bg'], fg=p['text_primary'], bd=0, width=2, cursor='hand2').pack(side='left', padx=2)
            tk.Spinbox(sz_row, from_=8, to=240, textvariable=self._v_size, width=4,
                       command=lambda: set_sz(self._v_size.get()), bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left')
            tk.Button(sz_row, text='+', command=lambda: set_sz(self._v_size.get() + 2), bg=p['card_bg'], fg=p['text_primary'], bd=0, width=2, cursor='hand2').pack(side='left', padx=2)
            ttk.Scale(sz_row, from_=12, to=140, variable=self._v_size, orient='horizontal',
                      command=lambda v: self.ui.edit(c, 'size', int(round(float(v))), style=True)).pack(side='left', fill='x', expand=True, padx=(4, 0))

            # Colors: Text | Outline | Background + BG Toggle
            col_row = tk.Frame(b_fs, bg=p['secondary_panel_bg'])
            col_row.pack(fill='x', pady=4)
            for key, lbl in [('color', 'Màu chữ'), ('edge', 'Viền'), ('bg_color', 'Nền')]:
                hx = st.get(key, '#FFFFFF')
                def pick(k0=key):
                    col = colorchooser.askcolor(st.get(k0, '#FFFFFF'), parent=self.ui.r)[1]
                    if col:
                        self.ui.edit(c, k0, col, style=True)
                        self.render(); self.ui.inspector()
                tk.Button(
                    col_row, text=lbl, command=pick, bg=hx,
                    fg='#111111' if len(hx) == 7 and int(hx[1:3], 16) > 170 else '#FFFFFF',
                    bd=0, padx=6, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
                ).pack(side='left', fill='x', expand=True, padx=2)

            v_bgen = tk.BooleanVar(value=bool(st.get('bg_enabled', False)))
            tk.Checkbutton(
                b_fs, text='Bật khung nền văn bản', variable=v_bgen,
                command=lambda: (self.ui.edit(c, 'bg_enabled', v_bgen.get(), style=True), self.ui.refresh(False)),
                bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10),
            ).pack(anchor='w', pady=(2, 2))

            for lbl, key, hi in [('Độ dày viền', 'outline', 16), ('Đổ bóng', 'shadow', 16), ('Độ mờ %', 'alpha', 100)]:
                sr = tk.Frame(b_fs, bg=p['secondary_panel_bg'])
                sr.pack(fill='x', pady=2)
                tk.Label(sr, text=lbl, width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
                sv = tk.IntVar(value=int(st.get(key, 100 if key == 'alpha' else 2)))
                ttk.Scale(sr, from_=0, to=hi, variable=sv, orient='horizontal',
                          command=lambda v, k0=key: self.ui.edit(c, k0, int(round(float(v))), style=True)).pack(side='left', fill='x', expand=True)

        # ---------- 04. BỐ CỤC, CĂN CHỈNH, SỐ HÀNG & KHOẢNG CÁCH ----------
        b_lay = self._section_frame(f, 'layout', '03. Căn chỉnh, Số hàng & Khoảng cách')
        if b_lay is not None:
            al_row = tk.Frame(b_lay, bg=p['secondary_panel_bg'])
            al_row.pack(fill='x', pady=(0, 4))
            for anc_v, anc_l in [(4, 'Trái'), (5, 'Giữa'), (6, 'Phải')]:
                is_al = (int(st.get('anchor', 5)) == anc_v)
                tk.Button(
                    al_row, text=anc_l,
                    command=lambda a0=anc_v: (self.ui.edit(c, 'anchor', a0, style=True), self.render(), self.ui.refresh(False)),
                    bg=p['accent'] if is_al else p['card_bg'],
                    fg=p['active_button_text'] if is_al else p['text_primary'],
                    bd=0, padx=6, pady=3, cursor='hand2', font=('Segoe UI', -10),
                ).pack(side='left', fill='x', expand=True, padx=1)

            r_rows = tk.Frame(b_lay, bg=p['secondary_panel_bg'])
            r_rows.pack(fill='x', pady=(0, 4))
            tk.Label(r_rows, text='Số hàng:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 4))
            cur_mr = int(st.get('max_rows', 0))
            for val, lbl in [(0, 'Auto'), (1, '1'), (2, '2'), (3, '3'), (4, '4'), (5, '5')]:
                is_a = (cur_mr == val)
                tk.Button(
                    r_rows, text=lbl,
                    command=lambda v0=val: (self.ui.edit(c, 'max_rows', v0, style=True), self.render(), self.ui.refresh(False)),
                    bg=p['accent'] if is_a else p['card_bg'],
                    fg=p['active_button_text'] if is_a else p['text_primary'],
                    bd=0, padx=6, pady=2, cursor='hand2', font=('Segoe UI Semibold', -10),
                ).pack(side='left', padx=1)

            r_wm = tk.Frame(b_lay, bg=p['secondary_panel_bg'])
            r_wm.pack(fill='x', pady=(0, 4))
            cur_wm = st.get('wrap_mode', 'balanced')
            for wm_k, wm_lbl in [('balanced', 'Cân bằng dòng'), ('max_rows', 'Tối đa dòng')]:
                is_w = (cur_wm == wm_k)
                tk.Button(
                    r_wm, text=wm_lbl,
                    command=lambda k0=wm_k: (self.ui.edit(c, 'wrap_mode', k0, style=True), self.render(), self.ui.refresh(False)),
                    bg=p['accent'] if is_w else p['card_bg'],
                    fg=p['active_button_text'] if is_w else p['text_primary'],
                    bd=0, padx=6, pady=2, cursor='hand2', font=('Segoe UI', -10),
                ).pack(side='left', fill='x', expand=True, padx=(0, 3))

            cw, ch = self.ui._current_canvas_dims()
            _wr, _nr, warn_msg = L.wrap_text_for_box(
                c.get('text', ''), max_rows=cur_mr, wrap_mode=cur_wm,
                box_w=st.get('box_w', 84), font_size=st.get('size', 40), shape=(cw, ch),
            )
            if warn_msg:
                tk.Label(b_lay, text='⚠ ' + warn_msg, bg=p['secondary_panel_bg'], fg=p.get('status_warn', '#F59E0B'),
                         font=('Segoe UI', -9), wraplength=220, justify='left', anchor='w').pack(fill='x', pady=(0, 4))

            sp_row = tk.Frame(b_lay, bg=p['secondary_panel_bg'])
            sp_row.pack(fill='x', pady=2)
            tk.Label(sp_row, text='Giãn chữ:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            v_sp = tk.IntVar(value=int(st.get('spacing', 0)))
            ttk.Scale(sp_row, from_=0, to=20, variable=v_sp, orient='horizontal',
                      command=lambda v: self.ui.edit(c, 'spacing', int(round(float(v))), style=True)).pack(side='left', fill='x', expand=True)

            ls_row = tk.Frame(b_lay, bg=p['secondary_panel_bg'])
            ls_row.pack(fill='x', pady=2)
            tk.Label(ls_row, text='Giãn dòng:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            v_ls = tk.DoubleVar(value=float(st.get('line_spacing', 1.2)))
            ttk.Scale(ls_row, from_=0.9, to=2.2, variable=v_ls, orient='horizontal',
                      command=lambda v: self.ui.edit(c, 'line_spacing', round(float(v), 2), style=True)).pack(side='left', fill='x', expand=True)

            va_row = tk.Frame(b_lay, bg=p['secondary_panel_bg'])
            va_row.pack(fill='x', pady=(4, 2))
            cur_va = st.get('v_anchor', 'bottom')
            for va_k, va_l in [('top', 'Neo trên'), ('middle', 'Neo giữa'), ('bottom', 'Neo dưới')]:
                is_va = (cur_va == va_k)
                tk.Button(
                    va_row, text=va_l,
                    command=lambda k0=va_k: (self.ui.edit(c, 'v_anchor', k0, style=True), self.render(), self.ui.refresh(False)),
                    bg=p['accent'] if is_va else p['card_bg'],
                    fg=p['active_button_text'] if is_va else p['text_primary'],
                    bd=0, padx=4, pady=2, cursor='hand2', font=('Segoe UI', -9),
                ).pack(side='left', fill='x', expand=True, padx=1)

        # ---------- 05. VỊ TRÍ X/Y, CHIỀU RỘNG & GÓC XOAY ----------
        b_pos = self._section_frame(f, 'position', '04. Vị trí X/Y, Chiều rộng & Xoay')
        if b_pos is not None:
            for lbl, key, lo, hi in [
                ('Vị trí X %', 'x', 0, 100),
                ('Vị trí Y %', 'y', 0, 100),
                ('Chiều rộng %', 'box_w', 20, 100),
                ('Góc xoay °', 'angle', -180, 180),
            ]:
                pr = tk.Frame(b_pos, bg=p['secondary_panel_bg'])
                pr.pack(fill='x', pady=2)
                tk.Label(pr, text=lbl, width=11, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
                pv = tk.IntVar(value=int(st.get(key, 84 if key == 'box_w' else 0)))
                ttk.Scale(pr, from_=lo, to=hi, variable=pv, orient='horizontal',
                          command=lambda v, k0=key: self.ui.edit(c, k0, int(round(float(v))), style=True)).pack(side='left', fill='x', expand=True)

            qp = tk.Frame(b_pos, bg=p['secondary_panel_bg'])
            qp.pack(fill='x', pady=(4, 2))
            for lbl, xy in [('Trên', (50, 16)), ('Giữa', (50, 50)), ('An toàn (82%)', (50, 82))]:
                tk.Button(
                    qp, text=lbl,
                    command=lambda pos=xy: (sync_style_changes(self.ui, c, {'x': pos[0], 'y': pos[1]}, mark_undo=True), self.render(), self.ui.refresh(False)),
                    bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=5, pady=2, cursor='hand2', font=('Segoe UI', -9),
                ).pack(side='left', fill='x', expand=True, padx=1)

        # ---------- 06. HIỆU ỨNG CHỮ & TIỆN ÍCH ----------
        b_fx = self._section_frame(f, 'effects', '05. Hiệu ứng chữ & SRT')
        if b_fx is not None:
            v_fx = tk.StringVar(value=st.get('effect', L.EFFECTS[0]))
            cb_fx = ttk.Combobox(b_fx, textvariable=v_fx, values=L.EFFECTS, state='readonly', width=20)
            cb_fx.pack(fill='x', pady=(0, 6))
            cb_fx.bind('<<ComboboxSelected>>', lambda _e: (self.ui.edit(c, 'effect', v_fx.get(), style=True), self.ui.refresh(False)))
            for title, fn in [('Nhập SRT', self.ui.import_sub), ('Xuất SRT / ASS', self.ui.save_sub)]:
                tk.Button(b_fx, text=title, command=fn, bg=p['card_bg'], fg=p['text_primary'],
                          bd=0, pady=4, cursor='hand2', font=('Segoe UI', -10)).pack(fill='x', pady=2)

        try:
            self._cv.yview_moveto(y_prev)
        except Exception:
            pass

    # ---------- CLEAN A–Z FONT DROPDOWN (REAL TYPEFACE, ZERO STARS/FAVORITES/BOLD PACK) ----------
    def _toggle_font_picker(self):
        self._font_picker_open = not self._font_picker_open
        self.render()

    def _refresh_font_list(self):
        self.ui.fonts = font_manager.refresh_fonts(self.ui.r)
        self.ui.status(f'Đã làm mới {len(self.ui.fonts)} font hệ thống (A–Z)')
        self.render()

    def _import_font_file(self):
        fp = fd.askopenfilename(parent=self.ui.r, title='Thêm Font (.TTF / .OTF)', filetypes=[('Font files', '*.ttf *.otf')])
        if not fp:
            return
        try:
            stem, _dst = font_manager.import_custom_font_file(fp)
            self.ui.fonts = font_manager.list_real_fonts(self.ui.r)
            self.ui.status(f'Đã thêm font: {stem}')
            self.render()
        except Exception as exc:
            mb.showerror('Lỗi nhập font', str(exc), parent=self.ui.r)

    def _build_clean_font_dropdown(self, parent, c, cur_font):
        p = self.tm.colors
        box = tk.Frame(parent, bg=p['main_panel_bg'], padx=6, pady=6, highlightthickness=1, highlightbackground=p['border_primary'])
        box.pack(fill='x', pady=(0, 6))

        # Search bar with debounce
        v_q = tk.StringVar(value=self._font_query)
        ent_q = tk.Entry(box, textvariable=v_q, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                         bd=0, highlightthickness=1, highlightbackground=p['input_border'], font=('Segoe UI', -10))
        ent_q.pack(fill='x', ipady=4, pady=(0, 5))

        def _on_q(*_):
            self._font_query = v_q.get()
            if self._search_timer:
                self.after_cancel(self._search_timer)
            self._search_timer = self.after(120, self.render)
        v_q.trace_add('write', _on_q)

        # Pure A–Z font list (cached in memory, lazy-paginated for 0 lag!)
        all_fonts = font_manager.list_real_fonts(self.ui.r)
        q = self._font_query.strip().lower()
        filtered = [fn for fn in all_fonts if q in fn.lower()] if q else all_fonts
        shown = filtered[:self._font_page_limit]

        cur_low = cur_font.strip().lower()
        for fn in shown:
            is_sel = (fn.lower() == cur_low)
            row_bg = p['active_bg'] if is_sel else p['card_bg']
            ph = font_manager.render_font_name_photo(
                fn, w=215, h=28, bg_hex=row_bg, fg_hex=p['text_primary'],
                selected=is_sel, accent_hex=p['accent'],
            )
            self._photo_refs.append(ph)

            def _apply_one(f_name=fn):
                sync_style_changes(self.ui, c, {'font': f_name}, mark_undo=True)
                self._font_picker_open = False
                self.render()
                self.ui.inspector()
                self.ui.refresh(False)

            tk.Button(
                box, image=ph, command=_apply_one, bg=row_bg, activebackground=p['hover_bg'],
                bd=0, relief='flat', cursor='hand2', anchor='w',
            ).pack(fill='x', pady=1)

        if len(filtered) > self._font_page_limit:
            tk.Button(
                box, text=f'Hiển thị thêm ({len(filtered) - self._font_page_limit} font)…',
                command=lambda: (setattr(self, '_font_page_limit', self._font_page_limit + 40), self.render()),
                bg=p['card_bg'], fg=p['accent'], bd=0, pady=4, cursor='hand2', font=('Segoe UI', -10),
            ).pack(fill='x', pady=(4, 0))

    def _pick_preset(self, name, st):
        c = self._active_sub()
        if not c:
            self.ui.status('Hãy chọn hoặc thêm một câu phụ đề trước')
            return
        if apply_preset_to_scope(self.ui, c, st):
            self.render()
            self.ui.status(f'Đã áp dụng mẫu "{name}" ({st["font"]})')
