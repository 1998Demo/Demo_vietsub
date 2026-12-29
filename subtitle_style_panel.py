"""DM Tun VN • Professional Subtitle & Text Studio Panel (Left Panel).
- Modern CapCut / Premiere / DaVinci-inspired flat layout synced 100% with ThemeManager
- 5-Tab Bar: [ Phụ đề ] [ Văn bản ] [ Hiệu ứng ] [ Dịch ] [ STT ]
- Professional Empty State with 3 quick actions + persistent Default Subtitle Style
- Exact 10 curated Vietnamese-ready Google Fonts (real-typeface floating dropdown, hover live preview, 1-click apply, cached)
- Zero-delay slider drag coalescing (live Canvas preview during drag, single Delta Undo batch commit on release)
- Two-way sync with 8-handle Bounding Box & Scope Sync (NO Font Favorites, NO Stars, NO Bold Font Pack, NO Font OS)."""
from copy import deepcopy
import json
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, ttk

import font_manager
import lettering as L
from studio_core import TEXT, subtitles
import text_case_engine as TCE

STYLE_SYNC_PREFS_PATH = Path.home() / '.dm_editor' / 'style_sync_prefs.json'

SYNCABLE_STYLE_KEYS = frozenset({
    'font', 'weight', 'size', 'color', 'edge',
    'outline', 'outline_enabled', 'outline_alpha', 'outline_join',
    'shadow', 'shadow_enabled', 'shadow_color', 'shadow_alpha', 'shadow_blur', 'shadow_dist', 'shadow_angle',
    'bold', 'italic', 'underline', 'strikeout', 'effect', 'accent_color',
    'fx_intensity', 'fx_speed', 'fx_dur', 'fx_delay', 'fx_angle', 'fx_blur', 'fx_glow', 'fx_depth', 'keyframes',
    'x', 'y', 'anchor', 'v_anchor', 'alpha', 'spacing', 'line_spacing',
    'bg_enabled', 'bg_color', 'bg_alpha', 'bg_radius', 'bg_pad_x', 'bg_pad_y', 'bg_mode',
    'angle', 'scale_x', 'scale_y', 'box_w', 'max_rows', 'wrap_mode',
    'keep_ratio', 'scale_stroke', 'scale_shadow',
})

QUICK_COLORS = (
    '#FFFFFF', '#FFE344', '#F97316', '#EF4444',
    '#38BDF8', '#22C55E', '#EC4899', '#A855F7', '#000000',
)

SCOPE_MAP = [
    ('Toàn bộ Track', 'track'),
    ('Từ câu hiện tại đến cuối', 'from_current'),
    ('Chỉ câu hiện tại', 'current'),
    ('Các câu đang chọn', 'selected'),
    ('Tất cả Track văn bản', 'all_text_tracks'),
]
VALID_SCOPES = {v for _lbl, v in SCOPE_MAP} | {'same_speaker'}


def _fast_clone(v):
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return deepcopy(v)


def inherit_track_style(m: dict, c: dict):
    """Apply Track Global Style & active case_mode to any newly created/imported subtitle or text clip (§09, §10)."""
    if not isinstance(m, dict) or not isinstance(c, dict):
        return c
    tk_id = c.get('k')
    if tk_id not in TEXT:
        return c
    ts_rec = (m.get('track_styles') or {}).get(tk_id)
    if isinstance(ts_rec, dict):
        gs = ts_rec.get('global_style') or {}
        if gs:
            st = c.setdefault('style', {})
            for k, v in gs.items():
                if k in SYNCABLE_STYLE_KEYS:
                    st[k] = _fast_clone(v)
        cm = ts_rec.get('case_mode')
        if cm and cm != 'none' and c.get('text'):
            c.setdefault('original_text', c['text'])
            c['text'] = TCE.transform_text_case(c['original_text'], cm)
            c['text_case_mode'] = cm
    return c


def _fmt_ms_full(ms):
    ms = max(0, int(ms or 0))
    h = ms // 3600000
    m = (ms // 60000) % 60
    s = (ms // 1000) % 60
    rem = ms % 1000
    return f'{h:02d}:{m:02d}:{s:02d}.{rem:03d}'


def _parse_ms_full(txt, fallback=0):
    try:
        s = (txt or '').strip().replace(',', '.')
        parts = s.split(':')
        if len(parts) == 3:
            h, m, sec = int(parts[0]), int(parts[1]), float(parts[2])
            return max(0, int(round((h * 3600 + m * 60 + sec) * 1000)))
        if len(parts) == 2:
            m, sec = int(parts[0]), float(parts[1])
            return max(0, int(round((m * 60 + sec) * 1000)))
        return max(0, int(round(float(s) * 1000)))
    except Exception:
        return int(fallback or 0)


def load_style_scope(path=None):
    p = Path(path or STYLE_SYNC_PREFS_PATH)
    if p.is_file():
        try:
            sc = json.loads(p.read_text(encoding='utf-8')).get('style_scope', 'track')
            if sc in VALID_SCOPES:
                return sc
        except Exception:
            pass
    return 'track'


def save_style_scope(scope, path=None):
    sc = scope if scope in VALID_SCOPES else 'track'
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

    # Honor Global Sync Link toggle: if user explicitly turned Sync OFF, edit only current cue (§02)
    if scope is None and not getattr(ui, 'style_sync_enabled', True):
        return [c], 0

    sc = scope or getattr(ui, 'style_scope', 'track')
    if sc not in VALID_SCOPES:
        sc = 'track'

    if sc == 'all_text_tracks':
        candidates = [x for x in ui.m['clips'] if x.get('k') in TEXT]
    else:
        same_track = sorted(
            enumerate(x for x in ui.m['clips'] if x.get('k') == c['k']),
            key=lambda pair: (pair[1].get('a', 0), pair[1].get('b', 0), pair[0]),
        )
        ordered = [x for _i, x in same_track]

        sel_ids_all = set(getattr(ui, 'ids', set()) or set())
        multi_sel_same_track = [x for x in ordered if x['id'] in sel_ids_all]
        if scope is None and sc == 'selected':
            candidates = multi_sel_same_track or [c]
        elif sc == 'current':
            candidates = [c]
        elif sc == 'from_current':
            c_idx = next((i for i, x in enumerate(ordered) if x['id'] == c['id']), None)
            candidates = ordered[c_idx:] if c_idx is not None else [c]
        elif sc == 'track':
            candidates = ordered
        elif sc == 'same_speaker':
            role = c.get('role', 'NV1')
            candidates = [x for x in ordered if x.get('role', 'NV1') == role]
            if all(x['id'] != c['id'] for x in candidates):
                candidates = [c] + candidates
        else:
            candidates = ordered

    targets = []
    skipped = 0
    for x in candidates:
        if x.get('locked') or x.get('k') in locked_tracks:
            skipped += 1
        else:
            targets.append(x)
    return targets, skipped


def sync_style_changes(ui, c, changes, mark_undo=True, change_key=None, scope=None):
    safe_changes = {k: _fast_clone(v) for k, v in (changes or {}).items() if k in SYNCABLE_STYLE_KEYS}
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
            st[k] = _fast_clone(v)

    # Persist Track Global Style & bump style_revision for O(1) cache & new-cue inheritance (§09, §10, §12)
    eff_sc = scope or ('current' if not getattr(ui, 'style_sync_enabled', True) else getattr(ui, 'style_scope', 'track'))
    if eff_sc in ('track', 'all_text_tracks') and c:
        ts_map = ui.m.setdefault('track_styles', {})
        t_keys = ('S1', 'S2', 'T1') if eff_sc == 'all_text_tracks' else (c.get('k', 'S2'),)
        for tk_id in t_keys:
            rec = ts_map.setdefault(tk_id, {'track_id': tk_id, 'global_style': {}, 'case_mode': 'none', 'style_revision': 0})
            rec['global_style'].update({k: _fast_clone(v) for k, v in safe_changes.items()})
            rec['style_revision'] = int(rec.get('style_revision', 0)) + 1

    if mark_undo and delta_entries:
        if hasattr(ui, 'mark_delta'):
            ui.mark_delta(delta_entries, group=change_key)
        else:
            ui.mark(change_key)

    n = len(targets)
    if skipped > 0:
        msg = f'✓ Đã đồng bộ định dạng cho {n} câu phụ đề (bỏ qua {skipped} câu khóa)'
    else:
        msg = f'✓ Đã đồng bộ định dạng cho {n} câu phụ đề'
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
    ui.schedule_draw()
    if hasattr(ui, '_render_subtitle_overlay_live'):
        ui._render_subtitle_overlay_live(dragging_clip=c)
    else:
        ui._draw_overlays(dragging_clip=c)
    return True


class _PillToggle(tk.Canvas):
    """Crisp flat pill toggle switch synced to ThemeManager."""

    def __init__(self, parent, var, command, tm):
        p = tm.colors
        super().__init__(parent, width=34, height=18, bg=p['main_panel_bg'], highlightthickness=0, bd=0, cursor='hand2')
        self._var = var
        self._cmd = command
        self._tm = tm
        self._draw()
        self.bind('<Button-1>', self._toggle)

    def _toggle(self, _e=None):
        self._var.set(not self._var.get())
        self._draw()
        if self._cmd:
            self._cmd()

    def _draw(self):
        self.delete('all')
        p = self._tm.colors
        on = bool(self._var.get())
        fill = p['accent'] if on else p['input_bg']
        bd = p['accent'] if on else p['border_primary']
        self.create_oval(1, 1, 17, 17, fill=fill, outline=bd, width=1)
        self.create_oval(17, 1, 33, 17, fill=fill, outline=bd, width=1)
        self.create_rectangle(9, 1, 25, 17, fill=fill, outline=fill)
        kx = 25 if on else 9
        self.create_oval(kx - 6, 3, kx + 6, 15, fill='#FFFFFF', outline='')


class LiveSubtitleStylePanel(tk.Frame):
    """DM Tun VN • Professional 5-Tab 'Phụ đề & Văn bản' Panel."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(parent, bg=p['main_panel_bg'])
        self._bg_role = 'main_panel_bg'
        self.tm.register(self, bg='main_panel_bg')

        self._active_tab = 'basic'  # 'basic' | 'case' | 'fx' | 'motion'
        self._font_popup = None
        self._hover_restore = None
        self._photo_refs = []
        self._recent_colors = []
        self._adv_outline_open = False
        self._adv_shadow_open = False
        self._adv_bg_open = False
        self._adv_pos_open = True
        self._drag_origin = {}
        self._panel_expanded = False
        # Text Case state (§03–§06)
        self._case_mode = None
        self._case_scope = 'track'
        self._case_preview_clip_id = None
        self._case_base_text = None
        self._case_tip_win = None
        self._case_tip_tok = None
        self._case_protect_terms = True
        if not hasattr(self.ui, 'default_sub_style'):
            self.ui.default_sub_style = L.default('subtitle')

        # ---------- FIXED HEADER (§01) ----------
        hdr = tk.Frame(self, bg=p['main_panel_bg'], padx=10, pady=8)
        hdr.pack(fill='x')
        self._hdr = hdr
        tk.Label(hdr, text='Tt', bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Bold', -14)).pack(side='left', padx=(0, 6))
        tk.Label(hdr, text='Phụ đề & Văn bản', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        for ic, tip, fn in [
            ('⤡', 'Thu gọn panel', lambda: self._resize_panel(280)),
            ('⤢', 'Mở rộng panel', lambda: self._resize_panel(380)),
            ('↺', 'Đặt lại định dạng mặc định', self._reset_format),
        ]:
            b = tk.Button(hdr, text=ic, command=fn, bg=p['main_panel_bg'], fg=p['text_secondary'],
                          activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                          bd=0, padx=5, pady=2, cursor='hand2', font=('Segoe UI', -12))
            b.pack(side='right', padx=(2, 0))
            try:
                import icons
                icons.hint(b, tip)
            except Exception:
                pass

        # ---------- FIXED 4-TAB BAR (§01) ----------
        self._tab_bar = tk.Frame(self, bg=p['main_panel_bg'], padx=6)
        self._tab_bar.pack(fill='x')
        self._tab_btns = {}
        self._tab_lines = {}
        tabs_spec = [
            ('basic', 'Cơ bản'),
            ('case', 'Kiểu chữ'),
            ('fx', 'Hiệu ứng'),
            ('motion', 'Chuyển động'),
        ]
        for tk_key, tk_lbl in tabs_spec:
            col = tk.Frame(self._tab_bar, bg=p['main_panel_bg'])
            col.pack(side='left', fill='x', expand=True)
            btn = tk.Button(col, text=tk_lbl, command=lambda k=tk_key: self._select_tab(k),
                            bg=p['main_panel_bg'], fg=p['text_secondary'],
                            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                            bd=0, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11))
            btn.pack(fill='x')
            line = tk.Frame(col, bg=p['divider'], height=2)
            line.pack(fill='x')
            self._tab_btns[tk_key] = btn
            self._tab_lines[tk_key] = line

        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # ---------- SCROLLABLE BODY (NO HORIZONTAL SCROLL) ----------
        body_wrap = tk.Frame(self, bg=p['main_panel_bg'])
        body_wrap.pack(fill='both', expand=True)
        cv = tk.Canvas(body_wrap, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(body_wrap, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        self.tm.register(cv, bg='main_panel_bg')
        self._cv = cv

        self.inner = tk.Frame(cv, bg=p['main_panel_bg'], padx=10, pady=8)
        self.tm.register(self.inner, bg='main_panel_bg')
        self._win_id = cv.create_window((0, 0), window=self.inner, anchor='nw')
        self.inner.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(self._win_id, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

        self._style_tab_bar()
        self.render()

    def _resize_panel(self, target_w):
        try:
            self.ui.work.paneconfigure(self.ui.lib, width=max(265, min(420, int(target_w))))
        except Exception:
            pass

    def _select_tab(self, key):
        self._close_font_popup()
        self._hide_case_tooltip()
        # Backward-compat aliases
        key = {'text': 'basic', 'sub': 'case'}.get(key, key)
        c = self._active_sub()
        if key == 'trans':
            self.ui.tl_actions.open_translate_subtitle_dialog(c)
            return
        if key == 'stt':
            self.ui.tl_actions.open_stt_dialog(None)
            return
        if self._active_tab == key:
            return
        self._active_tab = key
        self._style_tab_bar()
        self.render()

    def _style_tab_bar(self):
        p = self.tm.colors
        for k, btn in self._tab_btns.items():
            active = (k == self._active_tab)
            btn.configure(
                bg=p['accent_bg'] if active else p['main_panel_bg'],
                fg=p['accent'] if active else p['text_secondary'],
            )
            self._tab_lines[k].configure(bg=p['accent'] if active else p['divider'])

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
            pair_id = c.get('pair')
            s1 = next((x for x in s1_list if pair_id and x.get('pair') == pair_id), None)
            if s1 is None:
                s1 = next((x for x in s1_list if x['a'] < c['b'] and x['b'] > c['a']), None)
            return s1, c
        if c['k'] == 'S1':
            pair_id = c.get('pair')
            s2 = next((x for x in s2_list if pair_id and x.get('pair') == pair_id), None)
            if s2 is None:
                s2 = next((x for x in s2_list if x['a'] < c['b'] and x['b'] > c['a']), None)
            return c, s2
        return None, c

    def _divider(self, parent, pady=7):
        tk.Frame(parent, bg=self.tm.colors['divider'], height=1).pack(fill='x', pady=pady)

    def _reset_format(self):
        c = self._active_sub()
        d = L.default('subtitle')
        if c:
            sync_style_changes(self.ui, c, d, mark_undo=True)
            self.ui._draw_overlays(dragging_clip=c)
            self.ui.inspector()
        else:
            self.ui.default_sub_style = d
            self.ui.status('Đã đặt lại định dạng phụ đề mặc định (Be Vietnam Pro ExtraBold)')
        self.render()

    def _apply_style(self, c, changes, mark_undo=True, redraw_panel=False):
        if c is None:
            self.ui.default_sub_style.update(changes)
            self.ui.status('Đã cập nhật định dạng mặc định cho phụ đề mới')
            if redraw_panel:
                self.render()
            return
        sync_style_changes(self.ui, c, changes, mark_undo=mark_undo)
        if hasattr(self.ui, '_render_subtitle_overlay_live'):
            self.ui._render_subtitle_overlay_live(dragging_clip=c)
        else:
            self.ui._draw_overlays(dragging_clip=c)
        if redraw_panel:
            self.render()

    def _begin_drag(self, c, key):
        if c is None:
            return
        self._drag_origin[key] = deepcopy(c['style'].get(key))

    def _live_drag(self, c, key, val):
        if c is None:
            self.ui.default_sub_style[key] = val
            return
        c['style'][key] = val
        # Coalesced 60 FPS Subtitle Overlay update (<1.5ms, ZERO FFmpeg, ZERO Timeline rebuild, ZERO Undo spam!)
        self._pending_drag_clip = c
        if not getattr(self, '_sub_drag_timer', None):
            def _flush():
                self._sub_drag_timer = None
                dc = getattr(self, '_pending_drag_clip', None)
                if dc is not None and self.winfo_exists():
                    if hasattr(self.ui, '_render_subtitle_overlay_live'):
                        self.ui._render_subtitle_overlay_live(dragging_clip=dc)
                    else:
                        self.ui._draw_overlays(dragging_clip=dc)
            self._sub_drag_timer = self.after(12, _flush)

    def _commit_drag(self, c, key, val):
        if c is None:
            self.ui.default_sub_style[key] = val
            return
        if getattr(self, '_sub_drag_timer', None):
            try:
                self.after_cancel(self._sub_drag_timer)
            except Exception:
                pass
            self._sub_drag_timer = None
        orig = self._drag_origin.pop(key, None)
        if orig is not None:
            c['style'][key] = orig  # Restore so Delta Undo records exact old -> new transition
        sync_style_changes(self.ui, c, {key: val}, mark_undo=True, change_key=(c['id'], key))
        if hasattr(self.ui, '_render_subtitle_overlay_live'):
            self.ui._render_subtitle_overlay_live(dragging_clip=c)
        else:
            self.ui._draw_overlays(dragging_clip=c)

    def sync_from_selection(self):
        self._close_font_popup()
        self.render()

    def render(self):
        y_prev = self._cv.yview()[0] if hasattr(self, '_cv') else 0.0
        for w in self.inner.winfo_children():
            w.destroy()
        self._photo_refs = []
        self._style_tab_bar()
        p = self.tm.colors
        f = self.inner
        c = self._active_sub()

        if self._active_tab == 'case':
            self._render_case_block(f, c, p)
            self._divider(f, pady=6)
            self._render_subtitle_tab(f, c, p)
        elif self._active_tab == 'fx':
            self._render_effects_tab(f, c, p)
        elif self._active_tab == 'motion':
            self._render_motion_tab(f, c, p)
        else:
            self._render_text_tab(f, c, p)

        def _restore_y(yp=y_prev):
            try:
                if self._cv.winfo_exists():
                    bbox = self._cv.bbox('all')
                    if bbox:
                        self._cv.configure(scrollregion=bbox)
                    if yp > 0.0:
                        self._cv.yview_moveto(yp)
            except Exception:
                pass
        self.after_idle(_restore_y)

    # =========================================================================
    # EMPTY STATE (§04)
    # =========================================================================
    def _render_empty_state(self, f, p):
        card = tk.Frame(f, bg=p['secondary_panel_bg'], padx=12, pady=14)
        card.pack(fill='x', pady=(2, 8))
        tk.Label(card, text='CC', bg=p['accent_bg'], fg=p['accent'],
                 font=('Segoe UI Bold', -14), padx=10, pady=4).pack(pady=(0, 6))
        tk.Label(card, text='Chưa có phụ đề', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack()
        tk.Label(card, text='Thêm phụ đề hoặc nhận diện lời thoại trực tiếp từ video.',
                 bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10),
                 wraplength=250, justify='center').pack(pady=(3, 10))
        for lbl, fn, accent_b in [
            ('+ Thêm phụ đề', self._add_sub_with_defaults, True),
            ('Bóc phụ đề bằng AI', lambda: self.ui.tl_actions.open_stt_dialog(None), False),
            ('Nhập SRT / ASS', self.ui.import_sub, False),
        ]:
            tk.Button(
                card, text=lbl, command=fn,
                bg=p['accent'] if accent_b else p['card_bg'],
                fg=p['active_button_text'] if accent_b else p['text_primary'],
                activebackground=p['accent_hover'] if accent_b else p['hover_bg'],
                bd=0, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11),
            ).pack(fill='x', pady=2)

        tk.Label(f, text='THIẾT LẬP ĐỊNH DẠNG MẶC ĐỊNH', bg=p['main_panel_bg'], fg=p['text_muted'],
                 font=('Segoe UI Semibold', -10), anchor='w').pack(fill='x', pady=(4, 4))

    def _add_sub_with_defaults(self):
        return self._add_sub_at_playhead()

    def _add_sub_at_playhead(self):
        """Add a real subtitle cue at current Playhead on active subtitle track (S2/S1),
        respecting track lock, video duration bounds, default style & Undo (§02, §03)."""
        cur = self._active_sub()
        track_k = cur['k'] if (cur and cur.get('k') in ('S1', 'S2')) else 'S2'
        if track_k in self.ui.m.get('locked', []):
            if hasattr(self.ui, 'status'):
                self.ui.status(f'Track {track_k} đang bị khóa — mở khóa trước khi thêm phụ đề.')
            return None
        self.ui.add(track_k)
        c = self._active_sub()
        if c and getattr(self.ui, 'default_sub_style', None):
            c['style'].update(deepcopy(self.ui.default_sub_style))
            if hasattr(self.ui, '_draw_overlays'):
                self.ui._draw_overlays(dragging_clip=c)
        self.render()
        return c

    def _add_text_at_playhead(self):
        """Add a free Text clip on T1 at current Playhead (3s default, clamped to video dur).
        Never creates S1/S2 subtitle clips unintentionally (§03)."""
        if 'T1' in self.ui.m.get('locked', []):
            if hasattr(self.ui, 'status'):
                self.ui.status('Track T1 đang bị khóa — mở khóa trước khi thêm văn bản.')
            return None
        self.ui.add('T1')
        c = self._active_sub()
        if c:
            dur = max(1000, int(self.ui.m.get('dur') or 10000))
            a = max(0, min(dur - 200, int(getattr(self.ui, 'at', 0))))
            c['a'] = a
            c['b'] = min(dur, a + 3000)
            if hasattr(self.ui, 'draw'):
                self.ui.draw()
            if hasattr(self.ui, '_draw_overlays'):
                self.ui._draw_overlays(dragging_clip=c)
        self.render()
        return c

    def _copy_fx(self, c):
        import text_effects_engine as TE
        st = c.get('style', {})
        self._fx_clipboard = {k: st[k] for k in TE.FX_PARAM_KEYS if k in st}
        if hasattr(self.ui, 'status'):
            self.ui.status(f"Đã sao chép hiệu ứng ({self._fx_clipboard.get('effect', 'none')})")

    def _paste_fx(self, c):
        cb = getattr(self, '_fx_clipboard', None)
        if not cb:
            if hasattr(self.ui, 'status'):
                self.ui.status('Chưa có hiệu ứng nào trong bộ nhớ tạm.')
            return
        self._apply_style(c, dict(cb), mark_undo=True, redraw_panel=True)
        if hasattr(self.ui, 'status'):
            self.ui.status(f"Đã dán hiệu ứng ({cb.get('effect', 'none')})")

    def _reset_fx(self, c):
        import text_effects_engine as TE
        defaults = {k: TE.PARAM_META[k]['default'] for k in TE.FX_PARAM_KEYS if k in TE.PARAM_META}
        self._apply_style(c, defaults, mark_undo=True, redraw_panel=True)

    def _clear_fx(self, c):
        self._apply_style(c, {'effect': 'none'}, mark_undo=True, redraw_panel=True)

    def _render_scope_row(self, f, p):
        """Real scope selector synced to ui.style_sync_scope (default: Đối tượng hiện tại §14)."""
        self._divider(f, pady=4)
        row = tk.Frame(f, bg=p['main_panel_bg'])
        row.pack(fill='x', pady=(2, 6))
        tk.Label(row, text='Áp dụng cho:', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        scopes = [
            ('current', 'Đối tượng hiện tại'),
            ('selected', 'Các đối tượng đang chọn'),
            ('from_current', 'Từ câu hiện tại đến cuối Track'),
            ('track', 'Toàn bộ Track'),
        ]
        cur_k = getattr(self.ui, 'style_sync_scope', 'current')
        k_to_l = dict(scopes)
        l_to_k = {l: k for k, l in scopes}
        v_sc = tk.StringVar(value=k_to_l.get(cur_k, 'Đối tượng hiện tại'))
        cb = ttk.Combobox(row, textvariable=v_sc, values=[l for _k, l in scopes], state='readonly')
        cb.pack(side='left', fill='x', expand=True)

        def _on_sc(_e=None):
            nk = l_to_k.get(v_sc.get(), 'current')
            self.ui.style_sync_scope = nk
            if hasattr(self.ui, 'status'):
                self.ui.status(f'Phạm vi áp dụng hiệu ứng: {v_sc.get()}')

        cb.bind('<<ComboboxSelected>>', _on_sc)

    # =========================================================================
    # TAB 1: PHỤ ĐỀ (§05)
    # =========================================================================
    def _render_subtitle_tab(self, f, c, p):
        if not c:
            self._render_empty_state(f, p)
            self._render_text_controls(f, None, self.ui.default_sub_style, p)
            return

        same_t = subtitles(self.ui.m, c['k'])
        cue_idx = next((i for i, x in enumerate(same_t) if x['id'] == c['id']), 0)
        total = max(1, len(same_t))

        # Row: Câu 12/42   [ < ] [ > ]
        r_nav = tk.Frame(f, bg=p['main_panel_bg'])
        r_nav.pack(fill='x', pady=(0, 6))
        tk.Label(r_nav, text=f'Câu {cue_idx + 1}/{total}', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')

        def _jump(delta):
            ni = max(0, min(len(same_t) - 1, cue_idx + delta))
            nc = same_t[ni]
            self.ui.choose(nc, False, False)
            self.ui.at = nc['a'] + min(120, max(0, (nc['b'] - nc['a']) // 2))
            self.ui._draw_overlays(dragging_clip=nc)
            self.render()

        tk.Button(r_nav, text='>', command=lambda: _jump(1), bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, width=3, pady=2, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='right', padx=(3, 0))
        tk.Button(r_nav, text='<', command=lambda: _jump(-1), bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, width=3, pady=2, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='right')

        # Row: [ Nhân vật ▼ ]  [ ▶ Phát lại ]
        r_spk = tk.Frame(f, bg=p['main_panel_bg'])
        r_spk.pack(fill='x', pady=(0, 6))
        roles = sorted({x.get('role', 'NV1') for x in same_t} | {'NV1', 'NV2', 'NV3', 'Nam', 'Nữ', 'Người kể'})
        v_role = tk.StringVar(value=c.get('role', 'NV1'))
        cb_r = ttk.Combobox(r_spk, textvariable=v_role, values=roles, width=14)
        cb_r.pack(side='left', fill='x', expand=True)
        cb_r.bind('<<ComboboxSelected>>', lambda _e: self.ui.edit(c, 'role', v_role.get()))
        cb_r.bind('<Return>', lambda _e: self.ui.edit(c, 'role', v_role.get()))

        def _replay_cue():
            self.ui.at = c['a']
            if not self.ui.playing:
                self.ui.play()
        tk.Button(r_spk, text='▶ Phát lại', command=_replay_cue, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right', padx=(6, 0))

        # Row: Time [ 00:00:12.500 ] → [ 00:00:15.200 ] + Duration
        r_tm = tk.Frame(f, bg=p['main_panel_bg'])
        r_tm.pack(fill='x', pady=(0, 2))
        v_st = tk.StringVar(value=_fmt_ms_full(c['a']))
        v_en = tk.StringVar(value=_fmt_ms_full(c['b']))
        e_st = tk.Entry(r_tm, textvariable=v_st, width=12, bg=p['input_bg'], fg=p['text_primary'],
                        insertbackground=p['text_primary'], bd=0, highlightthickness=1, highlightbackground=p['input_border'],
                        font=('Consolas', -11), justify='center')
        e_st.pack(side='left', fill='x', expand=True, ipady=4)
        tk.Label(r_tm, text='→', bg=p['main_panel_bg'], fg=p['text_muted'], padx=4).pack(side='left')
        e_en = tk.Entry(r_tm, textvariable=v_en, width=12, bg=p['input_bg'], fg=p['text_primary'],
                        insertbackground=p['text_primary'], bd=0, highlightthickness=1, highlightbackground=p['input_border'],
                        font=('Consolas', -11), justify='center')
        e_en.pack(side='left', fill='x', expand=True, ipady=4)

        def _commit_times(_e=None):
            na = _parse_ms_full(v_st.get(), c['a'])
            nb = max(na + 200, _parse_ms_full(v_en.get(), c['b']))
            self.ui.edit(c, 'a', na)
            self.ui.edit(c, 'b', nb)
            self.render()
        e_st.bind('<Return>', _commit_times); e_st.bind('<FocusOut>', _commit_times)
        e_en.bind('<Return>', _commit_times); e_en.bind('<FocusOut>', _commit_times)

        dur_s = max(0.0, (c['b'] - c['a']) / 1000.0)
        tk.Label(f, text=f'Thời lượng: {dur_s:.2f} giây', bg=p['main_panel_bg'], fg=p['text_muted'],
                 font=('Segoe UI', -10), anchor='w').pack(fill='x', pady=(2, 6))

        # Multiline Unlocked Editors: S1 (Original) + S2 (Translated)
        s1_clip, s2_clip = self._find_paired_s1_s2(c)
        if s1_clip is not None:
            tk.Label(f, text='Nội dung gốc (S1)', bg=p['main_panel_bg'], fg=p['text_secondary'],
                     font=('Segoe UI', -10), anchor='w').pack(fill='x')
            t_s1 = tk.Text(f, height=2, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                           bd=0, highlightthickness=1, highlightbackground=p['input_border'],
                           padx=7, pady=5, wrap='word', undo=True, font=('Segoe UI', -12))
            t_s1.pack(fill='x', pady=(2, 6))
            t_s1.insert('1.0', s1_clip.get('text', ''))
            t_s1.edit_modified(False)
            self._txt_s1 = t_s1

            def _on_s1(_e=None, cl=s1_clip, w=t_s1):
                if w.edit_modified():
                    w.edit_modified(False)
                    self.ui.edit(cl, 'text', w.get('1.0', 'end-1c'))
            t_s1.bind('<<Modified>>', _on_s1)

        target_edit = s2_clip or c
        lbl_tr = 'Bản dịch (S2)' if target_edit['k'] == 'S2' else f"Nội dung ({target_edit['k']})"
        tk.Label(f, text=lbl_tr, bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10), anchor='w').pack(fill='x')
        t_s2 = tk.Text(f, height=3, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                       bd=0, highlightthickness=1, highlightbackground=p['focus_border'],
                       padx=7, pady=5, wrap='word', undo=True, font=('Segoe UI', -12))
        t_s2.pack(fill='x', pady=(2, 8))
        t_s2.insert('1.0', target_edit.get('text', ''))
        t_s2.edit_modified(False)
        self._txt_s2 = t_s2

        def _on_s2(_e=None, cl=target_edit, w=t_s2):
            if w.edit_modified():
                w.edit_modified(False)
                self.ui.edit(cl, 'text', w.get('1.0', 'end-1c'))
        t_s2.bind('<<Modified>>', _on_s2)

        # Action row 1: [+ Thêm] [Tách] [Gộp] [Xóa]
        r_act1 = tk.Frame(f, bg=p['main_panel_bg'])
        r_act1.pack(fill='x', pady=(0, 5))

        def _split_cue():
            mid = (c['a'] + c['b']) // 2
            self.ui.at = mid
            self.ui.split()
            self.render()

        def _merge_next():
            if cue_idx + 1 >= len(same_t):
                self.ui.status('Không có câu tiếp theo để gộp')
                return
            nxt = same_t[cue_idx + 1]
            self.ui.mark(('merge', c['id']))
            c['b'] = max(c['b'], nxt['b'])
            c['text'] = (c.get('text', '').strip() + ' ' + nxt.get('text', '').strip()).strip()
            self.ui.m['clips'] = [x for x in self.ui.m['clips'] if x['id'] != nxt['id']]
            self.ui.draw()
            self.ui._draw_overlays(dragging_clip=c)
            self.render()

        def _del_cue():
            self.ui.choose(c, False, False)
            self.ui.remove()
            self.render()

        for lbl, fn in [('+ Thêm', self._add_sub_with_defaults), ('Tách', _split_cue), ('Gộp', _merge_next), ('Xóa', _del_cue)]:
            tk.Button(r_act1, text=lbl, command=fn, bg=p['card_bg'], fg=p['text_primary'],
                      activebackground=p['hover_bg'], bd=0, pady=5, cursor='hand2',
                      font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True, padx=2)

        # Action row 2: [↻ Dịch lại câu đang chọn] [Tạo lại giọng]
        r_act2 = tk.Frame(f, bg=p['main_panel_bg'])
        r_act2.pack(fill='x')

        def _repair_selected_now():
            if hasattr(self.ui, 'trans_repair') and self.ui.trans_repair is not None:
                sel_ids = set(getattr(self.ui, 'ids', []) or [])
                sel_clips = [x for x in self.ui.m.get('clips', []) if x.get('id') in sel_ids and x.get('k') in ('S1', 'S2')]
                if not sel_clips:
                    sel_clips = [c]
                self.ui.trans_repair.repair_selected(sel_clips, allow_overwrite_manual=False)
            else:
                self.ui.tl_actions.open_translate_subtitle_dialog(c)

        tk.Button(r_act2, text='↻ Dịch lại câu đang chọn',
                  command=_repair_selected_now,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True, padx=(0, 3))

        def _revoice_single():
            import voice_studio as VS
            dlg = VS.open_voice_studio(self.ui)
            dlg.v_scope.set('Chỉ câu hiện tại')
            dlg._refresh_preflight()

        tk.Button(r_act2, text='Tạo lại giọng', command=_revoice_single,
                  bg=p['accent'], fg=p['active_button_text'], bd=0, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True, padx=(3, 0))

        # Action row 3: Shared animated [↻ Dịch lại câu lỗi  NN] + [Chỉ hiện S2] (§03, ChongTrungSub)
        if hasattr(self.ui, 'trans_repair') and self.ui.trans_repair is not None:
            import translation_repair_engine as _TRE
            r_act3 = tk.Frame(f, bg=p['main_panel_bg'])
            r_act3.pack(fill='x', pady=(6, 0))
            _TRE.SmartRepairButton(r_act3, self.ui, self.ui.trans_repair, compact=True).pack(side='left')
            if hasattr(self.ui, 'only_translation'):
                tk.Button(r_act3, text='Chỉ hiện S2', command=self.ui.only_translation,
                          bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=6, cursor='hand2',
                          font=('Segoe UI Semibold', -10)).pack(side='right', fill='x', expand=True, padx=(6, 0))

    # =========================================================================
    # 5 COMPACT CASE ICONS BLOCK (§03–§07: [AA] [aa] [Aa.] [Aa Aa] [aA])
    # =========================================================================
    def _hide_case_tooltip(self):
        tok = getattr(self, '_case_tip_tok', None)
        if tok:
            try:
                self.after_cancel(tok)
            except Exception:
                pass
            self._case_tip_tok = None
        tw = getattr(self, '_case_tip_win', None)
        if tw is not None:
            try:
                tw.destroy()
            except Exception:
                pass
            self._case_tip_win = None

    def _schedule_case_tooltip(self, widget, tip_text: str):
        self._hide_case_tooltip()
        def _show():
            self._case_tip_tok = None
            if not widget.winfo_exists():
                return
            p = self.tm.colors
            tw = tk.Toplevel(self.ui.r, bg=p['border_primary'])
            tw.overrideredirect(True)
            tw.attributes('-topmost', True)
            tk.Label(tw, text=tip_text, bg=p['modal_bg'], fg=p['text_primary'],
                     font=('Segoe UI', -11), padx=8, pady=4).pack(padx=1, pady=1)
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            tw.geometry(f'+{x}+{y}')
            self._case_tip_win = tw
        self._case_tip_tok = self.after(350, _show)

    def _restore_case_preview_if_needed(self):
        """Restore un-applied live case preview back to original text cleanly."""
        cid = getattr(self, '_case_preview_clip_id', None)
        base_t = getattr(self, '_case_base_text', None)
        if cid and base_t is not None:
            for cl in self.ui.m.get('clips', []):
                if cl.get('id') == cid:
                    cl['text'] = base_t
                    break
        self._case_preview_clip_id = None
        self._case_base_text = None

    def _render_global_scope_bar(self, f, c, p):
        """Top Unified Scope Bar + Sync Link Toggle (§02):
        Áp dụng cho   [ Toàn bộ Track ▼ ]   [ N câu ]   [ 🔗 ]"""
        if not hasattr(self.ui, 'style_sync_enabled'):
            self.ui.style_sync_enabled = True
        row = tk.Frame(f, bg=p['main_panel_bg'])
        row.pack(fill='x', pady=(0, 8))
        tk.Label(row, text='Áp dụng cho', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left', padx=(0, 6))

        rev_sc = {v: lbl for lbl, v in SCOPE_MAP}
        cur_sc = getattr(self.ui, 'style_scope', 'track')
        if cur_sc not in rev_sc:
            cur_sc = 'track'
            self.ui.style_scope = 'track'
        v_sc = tk.StringVar(value=rev_sc[cur_sc])
        cb = ttk.Combobox(row, textvariable=v_sc, values=[x[0] for x in SCOPE_MAP], state='readonly', width=15)
        cb.pack(side='left', fill='x', expand=True, padx=(0, 5))

        tgts, _sk = resolve_style_targets(self.ui, c) if c else ([], 0)
        cnt_lbl = tk.Label(row, text=f'{len(tgts):,} câu'.replace(',', '.'), bg=p['input_bg'],
                           fg=p['accent'] if self.ui.style_sync_enabled else p['text_muted'],
                           font=('Segoe UI Semibold', -10), padx=6, pady=3)
        cnt_lbl.pack(side='left', padx=(0, 4))

        sync_on = bool(self.ui.style_sync_enabled)
        b_link = tk.Button(
            row, text='∞', width=2,
            bg=p['accent'] if sync_on else p['card_bg'],
            fg=p['active_button_text'] if sync_on else p['text_muted'],
            activebackground=p['accent_hover'], bd=0, pady=2, cursor='hand2',
            font=('Segoe UI Bold', -12),
        )
        b_link.pack(side='right')
        b_link.bind('<Enter>', lambda _e: self._schedule_case_tooltip(
            b_link, 'Đồng bộ định dạng toàn bộ Track (Đang bật)' if self.ui.style_sync_enabled else 'Chỉnh sửa độc lập từng câu (Đang tắt)'
        ))
        b_link.bind('<Leave>', lambda _e: self._hide_case_tooltip())

        def _toggle_sync():
            self.ui.style_sync_enabled = not bool(getattr(self.ui, 'style_sync_enabled', True))
            self._hide_case_tooltip()
            self.render()
        b_link.configure(command=_toggle_sync)

        def _on_scope(_e=None):
            sc_key = dict(SCOPE_MAP).get(v_sc.get(), 'track')
            self.ui.style_scope = sc_key
            self._case_scope = sc_key
            if hasattr(self.ui, 'set_style_scope'):
                self.ui.set_style_scope(sc_key)
            else:
                save_style_scope(sc_key)
            self.render()
        cb.bind('<<ComboboxSelected>>', _on_scope)

    def _render_case_block(self, f, c, p):
        """Instant 1-Click 5 Compact Case Icons on ONE horizontal row (§07):
        [ AA ]  [ aa ]  [ Aa. ]  [ Aa Aa ]  [ aA ]
        NO extra Apply button, NO confirmation dialog — clicking applies immediately to active Track scope!
        Clicking the active icon again restores original_text."""
        card = tk.Frame(f, bg=p['secondary_panel_bg'], padx=10, pady=8,
                        highlightthickness=1, highlightbackground=p['border_secondary'])
        card.pack(fill='x', pady=(0, 8))

        ch = tk.Frame(card, bg=p['secondary_panel_bg'])
        ch.pack(fill='x', pady=(0, 6))
        tk.Label(ch, text='Aa', bg=p['secondary_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Bold', -13)).pack(side='left', padx=(0, 6))
        tk.Label(ch, text='Đổi kiểu chữ', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')

        is_disabled = (c is None)
        cur_mode = (c.get('text_case_mode') if c else None) or 'none'
        if cur_mode == 'none':
            cur_mode = None
        self._case_mode = cur_mode

        row5 = tk.Frame(card, bg=p['secondary_panel_bg'])
        row5.pack(fill='x')
        for i in range(5):
            row5.columnconfigure(i, weight=1, uniform='case5')

        def _on_click_case(m_key):
            if is_disabled or c is None:
                return
            self._hide_case_tooltip()
            # Clicking active icon again turns off case mode & restores original_text (§07)
            next_mode = None if (self._case_mode == m_key) else m_key
            eff_scope = 'current' if not getattr(self.ui, 'style_sync_enabled', True) else getattr(self.ui, 'style_scope', 'track')
            n_upd, n_skip = TCE.apply_case_batch(
                self.ui, c, next_mode, scope=eff_scope,
                protect_terms=self._case_protect_terms,
            )
            self._case_mode = next_mode
            if hasattr(self.ui, 'schedule_draw'):
                self.ui.schedule_draw()
            else:
                self.ui.draw()
            if hasattr(self.ui, 'request_preview_update'):
                self.ui.request_preview_update(c)
            elif hasattr(self.ui, '_render_subtitle_overlay_live'):
                self.ui._render_subtitle_overlay_live(dragging_clip=c)
            else:
                self.ui._draw_overlays(dragging_clip=c)
            if next_mode is None:
                self.ui.status(f'✓ Đã khôi phục kiểu chữ gốc cho {n_upd} câu phụ đề')
            else:
                self.ui.status(f'✓ Đã đồng bộ kiểu chữ cho {n_upd} câu phụ đề' + (f' (bỏ qua {n_skip} câu khóa)' if n_skip else ''))
            self.render()

        for col_i, (m_key, icon_txt, tip_vi) in enumerate(TCE.CASE_MODES):
            sel = (self._case_mode == m_key) and not is_disabled
            btn = tk.Button(
                row5, text=icon_txt,
                command=lambda mk=m_key: _on_click_case(mk),
                bg=p['accent'] if sel else (p['input_bg'] if is_disabled else p['card_bg']),
                fg=p['active_button_text'] if sel else (p['text_disabled'] if is_disabled else p['text_primary']),
                activebackground=p['accent_hover'], activeforeground=p['active_button_text'],
                highlightthickness=1, highlightbackground=p['accent'] if sel else p['border_primary'],
                bd=0, height=1, pady=7,
                cursor='arrow' if is_disabled else 'hand2',
                state='disabled' if is_disabled else 'normal',
                font=('Segoe UI Bold', -14 if len(icon_txt) <= 3 else -12),
            )
            btn.grid(row=0, column=col_i, sticky='ew', padx=(0 if col_i == 0 else 3, 0 if col_i == 4 else 3))
            btn.bind('<Enter>', lambda _e, w0=btn, t0=tip_vi, mk=m_key: (
                w0.configure(bg=p['hover_bg']) if (not is_disabled and self._case_mode != mk) else None,
                self._schedule_case_tooltip(w0, t0),
            ))
            btn.bind('<Leave>', lambda _e, w0=btn, mk=m_key: (
                w0.configure(bg=p['card_bg']) if (not is_disabled and self._case_mode != mk) else None,
                self._hide_case_tooltip(),
            ))

    def _render_motion_tab(self, f, c, p):
        """Tab 4: Chuyển động — quick motion effects + direction + speed + position."""
        self._render_effects_tab(f, c, p)

    # =========================================================================
    # TAB 1: CƠ BẢN (Top Scope Bar + Nội dung + 5 Icon 1-Chạm + Định dạng)
    # =========================================================================
    def _render_text_tab(self, f, c, p):
        self._render_global_scope_bar(f, c, p)
        if not c:
            self._render_empty_state(f, p)
            self._render_case_block(f, None, p)
            self._render_text_controls(f, None, self.ui.default_sub_style, p)
            return

        # A. Nội dung Header + Track Pill Badge (S1/S2/T1) + Char/Line Count + Copy/Undo (§02)
        nh = tk.Frame(f, bg=p['main_panel_bg'])
        nh.pack(fill='x', pady=(0, 4))
        tk.Label(nh, text='Nội dung', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(side='left')
        cur_txt = c.get('text', '')
        cnt_meta = tk.Label(
            nh, text=f"{len(cur_txt)} ký tự • {max(1, cur_txt.count(chr(10)) + 1)} dòng",
            bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10),
        )
        cnt_meta.pack(side='right')

        edit_row = tk.Frame(f, bg=p['input_bg'], padx=6, pady=5,
                            highlightthickness=1, highlightbackground=p['border_secondary'])
        edit_row.pack(fill='x', pady=(0, 8))
        tk.Label(edit_row, text=c.get('k', 'S2'), bg=p['accent'], fg=p['active_button_text'],
                 font=('Segoe UI Bold', -10), padx=6, pady=2).pack(side='left', anchor='n', padx=(0, 6), pady=2)

        t_live = tk.Text(edit_row, height=2, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                         bd=0, highlightthickness=0, padx=2, pady=2, wrap='word', undo=True,
                         font=('Segoe UI Semibold', -12))
        t_live.pack(side='left', fill='x', expand=True)
        t_live.insert('1.0', cur_txt)
        t_live.edit_modified(False)
        self._txt_s2 = t_live

        def _copy_cur():
            self.clipboard_clear()
            self.clipboard_append(t_live.get('1.0', 'end-1c'))
            self.ui.status('✓ Đã sao chép nội dung phụ đề')

        tk.Button(edit_row, text='↶', command=lambda: self.ui.history(False), bg=p['input_bg'],
                  fg=p['text_secondary'], bd=0, padx=3, cursor='hand2', font=('Segoe UI', -11)).pack(side='right', anchor='n')
        tk.Button(edit_row, text='⧉', command=_copy_cur, bg=p['input_bg'],
                  fg=p['text_secondary'], bd=0, padx=3, cursor='hand2', font=('Segoe UI', -11)).pack(side='right', anchor='n')

        def _on_live(_e=None, cl=c, w=t_live, ml=cnt_meta):
            if w.edit_modified():
                w.edit_modified(False)
                val = w.get('1.0', 'end-1c')
                self._case_base_text = val
                self._case_preview_clip_id = cl['id']
                ml.configure(text=f"{len(val)} ký tự • {max(1, val.count(chr(10)) + 1)} dòng")
                self.ui.edit(cl, 'text', val)
        t_live.bind('<<Modified>>', _on_live)

        # B. 5 Compact Case Icons Card (§03–§06)
        self._render_case_block(f, c, p)

        # C. Định dạng (10 curated fonts, B/I/U/S, Cỡ chữ, Căn lề, Màu chữ, Viền, Bóng, Nền, Vị trí)
        tk.Label(f, text='Định dạng', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13), anchor='w').pack(fill='x', pady=(2, 4))
        self._render_text_controls(f, c, c['style'], p)

    def _render_text_controls(self, f, c, st, p):
        cur_font = st.get('font', font_manager.DEFAULT_FONT_FAMILY)
        cur_weight = st.get('weight', font_manager.DEFAULT_FONT_WEIGHT)

        # C. Font chữ (Exact 10 curated fonts floating dropdown, §07–§08)
        r_f = tk.Frame(f, bg=p['main_panel_bg'])
        r_f.pack(fill='x', pady=(0, 6))
        tk.Label(r_f, text='Font chữ', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        self._font_btn = tk.Button(
            r_f, text=f'{cur_font}', anchor='w',
            command=lambda: self._toggle_font_popup(c, cur_font),
            bg=p['input_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
            bd=0, highlightthickness=1, highlightbackground=p['accent'],
            padx=9, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11),
        )
        self._font_btn.pack(side='left', fill='x', expand=True)
        tk.Label(self._font_btn, text='▾', bg=p['input_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).place(relx=1.0, rely=0.5, anchor='e', x=-6)

        # Legacy non-curated font notice (never overwrites old project!)
        if not font_manager.is_curated_font(cur_font):
            ok_v, msg_v, _fb = font_manager.check_vietnamese_support(cur_font, self.ui.r)
            tk.Label(f, text=f'Font dự án cũ: {cur_font} ({msg_v})', bg=p['main_panel_bg'],
                     fg=p['status_warn'] if not ok_v else p['text_muted'],
                     font=('Segoe UI', -9), anchor='w').pack(fill='x', pady=(0, 4))

        # D. Weight dropdown (real weights only!) + [ B ] [ I ] [ U ] [ S ] (§09)
        r_wt = tk.Frame(f, bg=p['main_panel_bg'])
        r_wt.pack(fill='x', pady=(0, 8))
        real_weights = font_manager.get_font_weights(cur_font)
        if cur_weight not in real_weights:
            cur_weight = 'ExtraBold' if 'ExtraBold' in real_weights else ('Bold' if 'Bold' in real_weights else real_weights[0])
        self._v_weight = tk.StringVar(value=cur_weight)
        cb_w = ttk.Combobox(r_wt, textvariable=self._v_weight, values=real_weights, state='readonly', width=13)
        cb_w.pack(side='left', fill='x', expand=True, padx=(0, 6))

        def _on_weight(_e=None):
            w = self._v_weight.get()
            ch = {'weight': w, 'bold': w in ('SemiBold', 'Bold', 'ExtraBold', 'Black'), 'italic': w == 'Italic'}
            self._apply_style(c, ch, mark_undo=True, redraw_panel=True)
        cb_w.bind('<<ComboboxSelected>>', _on_weight)

        for key, lbl, fnt in [
            ('bold', 'B', ('Segoe UI', -11, 'bold')),
            ('italic', 'I', ('Segoe UI', -11, 'italic')),
            ('underline', 'U', ('Segoe UI', -11, 'underline')),
            ('strikeout', 'S', ('Segoe UI', -11, 'overstrike')),
        ]:
            active = bool(st.get(key))
            tk.Button(
                r_wt, text=lbl,
                command=lambda k0=key: self._apply_style(c, {k0: not st.get(k0)}, mark_undo=True, redraw_panel=True),
                bg=p['accent'] if active else p['card_bg'],
                fg=p['active_button_text'] if active else p['text_primary'],
                bd=0, width=3, pady=4, cursor='hand2', font=fnt,
            ).pack(side='left', padx=(0, 3))

        # E. Cỡ chữ: [ slider ] [ − ] [ 64 px ] [ + ] (8–300px, §09)
        r_sz = tk.Frame(f, bg=p['main_panel_bg'])
        r_sz.pack(fill='x', pady=(0, 8))
        tk.Label(r_sz, text='Cỡ chữ', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        self._v_size = tk.IntVar(value=int(st.get('size', 48)))

        def _step_sz(delta):
            nv = max(8, min(300, int(self._v_size.get()) + delta))
            self._v_size.set(nv)
            self._apply_style(c, {'size': nv}, mark_undo=True)

        sc_sz = ttk.Scale(r_sz, from_=12, to=180, variable=self._v_size, orient='horizontal',
                          command=lambda v: self._live_drag(c, 'size', int(round(float(v)))))
        sc_sz.pack(side='left', fill='x', expand=True, padx=(0, 6))
        sc_sz.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, 'size'))
        sc_sz.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, 'size', int(self._v_size.get())))
        tk.Button(r_sz, text='−', command=lambda: _step_sz(-2), bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, width=2, pady=2, cursor='hand2').pack(side='left', padx=(0, 2))
        e_sz = tk.Entry(r_sz, textvariable=self._v_size, width=4, justify='center', bg=p['input_bg'], fg=p['text_primary'],
                        insertbackground=p['text_primary'], bd=0, highlightthickness=1, highlightbackground=p['input_border'],
                        font=('Segoe UI Semibold', -11))
        e_sz.pack(side='left', ipady=3)
        e_sz.bind('<Return>', lambda _e: self._apply_style(c, {'size': max(8, min(300, int(self._v_size.get())))}, mark_undo=True))
        tk.Button(r_sz, text='+', command=lambda: _step_sz(2), bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, width=2, pady=2, cursor='hand2').pack(side='left', padx=(2, 0))

        # F. Căn lề: [ Trái ] [ Giữa ] [ Phải ] (§10)
        r_al = tk.Frame(f, bg=p['main_panel_bg'])
        r_al.pack(fill='x', pady=(0, 6))
        tk.Label(r_al, text='Căn lề', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        for anc_v, anc_l in [(4, '≡ Trái'), (5, '≡ Giữa'), (6, '≡ Phải')]:
            is_al = (int(st.get('anchor', 5)) == anc_v)
            tk.Button(
                r_al, text=anc_l,
                command=lambda a0=anc_v: self._apply_style(c, {'anchor': a0}, mark_undo=True, redraw_panel=True),
                bg=p['accent'] if is_al else p['card_bg'],
                fg=p['active_button_text'] if is_al else p['text_primary'],
                bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', fill='x', expand=True, padx=1)

        # G. Số dòng: [ Auto ] [ 1 ] [ 2 ] [ 3 ] [ 4 ] (§10)
        r_rw = tk.Frame(f, bg=p['main_panel_bg'])
        r_rw.pack(fill='x', pady=(0, 6))
        tk.Label(r_rw, text='Số dòng', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        cur_mr = int(st.get('max_rows', 2))
        for val, lbl in [(0, 'Auto'), (1, '1'), (2, '2'), (3, '3'), (4, '4')]:
            is_a = (cur_mr == val)
            tk.Button(
                r_rw, text=lbl,
                command=lambda v0=val: self._apply_style(c, {'max_rows': v0}, mark_undo=True, redraw_panel=True),
                bg=p['accent'] if is_a else p['card_bg'],
                fg=p['active_button_text'] if is_a else p['text_primary'],
                bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', fill='x', expand=True, padx=1)

        # H. Màu chữ: Quick swatches + Color Picker (§11)
        r_col = tk.Frame(f, bg=p['main_panel_bg'])
        r_col.pack(fill='x', pady=(2, 6))
        tk.Label(r_col, text='Màu chữ', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        cur_col = st.get('color', '#FFFFFF').upper()
        for hx in QUICK_COLORS[:6]:
            sel_c = (hx.upper() == cur_col)
            sw = tk.Button(
                r_col, text='', width=2, bg=hx, activebackground=hx, bd=0,
                highlightthickness=2 if sel_c else 1,
                highlightbackground=p['accent'] if sel_c else p['border_primary'],
                cursor='hand2',
                command=lambda h0=hx: self._pick_swatch(c, 'color', h0),
            )
            sw.pack(side='left', padx=2, ipady=2)
        tk.Button(r_col, text='🎨', command=lambda: self._open_color_dialog(c, 'color'),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=5, pady=2, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='right')

        self._divider(f, pady=6)

        # I. Viền chữ (§12): Toggle + Color swatch + Slider + px
        r_ol = tk.Frame(f, bg=p['main_panel_bg'])
        r_ol.pack(fill='x', pady=(0, 5))
        tk.Label(r_ol, text='Viền chữ', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        v_olen = tk.BooleanVar(value=bool(st.get('outline_enabled', True)))
        _PillToggle(r_ol, v_olen, lambda: self._apply_style(c, {'outline_enabled': v_olen.get()}, mark_undo=True, redraw_panel=True), self.tm).pack(side='left', padx=(0, 6))
        ol_hex = st.get('edge', '#000000')
        tk.Button(r_ol, text='', width=2, bg=ol_hex, activebackground=ol_hex, bd=0,
                  highlightthickness=1, highlightbackground=p['border_primary'], cursor='hand2',
                  command=lambda: self._open_color_dialog(c, 'edge')).pack(side='left', padx=(0, 6), ipady=2)
        v_ol = tk.IntVar(value=int(st.get('outline', 5)))
        sc_ol = ttk.Scale(r_ol, from_=0, to=20, variable=v_ol, orient='horizontal',
                          command=lambda v: self._live_drag(c, 'outline', int(round(float(v)))))
        sc_ol.pack(side='left', fill='x', expand=True, padx=(0, 5))
        sc_ol.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, 'outline'))
        sc_ol.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, 'outline', int(v_ol.get())))
        tk.Spinbox(r_ol, from_=0, to=20, textvariable=v_ol, width=3, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                   command=lambda: self._apply_style(c, {'outline': int(v_ol.get())}, mark_undo=True)).pack(side='left')

        # J. Đổ bóng (§13): Toggle + Opacity slider + %
        r_sh = tk.Frame(f, bg=p['main_panel_bg'])
        r_sh.pack(fill='x', pady=(0, 5))
        tk.Label(r_sh, text='Đổ bóng', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        v_shen = tk.BooleanVar(value=bool(st.get('shadow_enabled', True)))
        _PillToggle(r_sh, v_shen, lambda: self._apply_style(c, {'shadow_enabled': v_shen.get()}, mark_undo=True, redraw_panel=True), self.tm).pack(side='left', padx=(0, 6))
        if v_shen.get():
            v_sha = tk.IntVar(value=int(st.get('shadow_alpha', 60)))
            sc_sh = ttk.Scale(r_sh, from_=0, to=100, variable=v_sha, orient='horizontal',
                              command=lambda v: self._live_drag(c, 'shadow_alpha', int(round(float(v)))))
            sc_sh.pack(side='left', fill='x', expand=True, padx=(0, 5))
            sc_sh.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, 'shadow_alpha'))
            sc_sh.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, 'shadow_alpha', int(v_sha.get())))
            tk.Label(r_sh, text=f'{v_sha.get()}%', width=4, bg=p['input_bg'], fg=p['text_primary'],
                     font=('Segoe UI', -10), pady=2).pack(side='left')

        # K. Nền chữ (§14): Toggle + expandable details
        r_bg = tk.Frame(f, bg=p['main_panel_bg'])
        r_bg.pack(fill='x', pady=(0, 5))
        tk.Label(r_bg, text='Nền chữ', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        v_bgen = tk.BooleanVar(value=bool(st.get('bg_enabled', False)))
        _PillToggle(r_bg, v_bgen, lambda: self._apply_style(c, {'bg_enabled': v_bgen.get()}, mark_undo=True, redraw_panel=True), self.tm).pack(side='left', padx=(0, 6))
        if v_bgen.get():
            bg_hex = st.get('bg_color', '#000000')
            tk.Button(r_bg, text='', width=2, bg=bg_hex, activebackground=bg_hex, bd=0,
                      highlightthickness=1, highlightbackground=p['border_primary'], cursor='hand2',
                      command=lambda: self._open_color_dialog(c, 'bg_color')).pack(side='left', padx=(0, 6), ipady=2)
            v_bga = tk.IntVar(value=int(st.get('bg_alpha', 60)))
            sc_bga = ttk.Scale(r_bg, from_=0, to=100, variable=v_bga, orient='horizontal',
                               command=lambda v: self._live_drag(c, 'bg_alpha', int(round(float(v)))))
            sc_bga.pack(side='left', fill='x', expand=True, padx=(0, 4))
            sc_bga.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, 'bg_alpha'))
            sc_bga.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, 'bg_alpha', int(v_bga.get())))

        self._divider(f, pady=6)

        # L. Khoảng cách: Chữ [ 0 ]  Dòng [ 1.15 ] (§10)
        r_sp = tk.Frame(f, bg=p['main_panel_bg'])
        r_sp.pack(fill='x', pady=(0, 6))
        tk.Label(r_sp, text='Khoảng cách', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        tk.Label(r_sp, text='Chữ', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 3))
        v_csp = tk.IntVar(value=int(st.get('spacing', 0)))
        tk.Spinbox(r_sp, from_=0, to=20, textvariable=v_csp, width=4, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                   command=lambda: self._apply_style(c, {'spacing': int(v_csp.get())}, mark_undo=True)).pack(side='left', padx=(0, 8))
        tk.Label(r_sp, text='Dòng', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 3))
        v_lsp = tk.DoubleVar(value=float(st.get('line_spacing', 1.15)))
        tk.Spinbox(r_sp, from_=0.85, to=2.40, increment=0.05, textvariable=v_lsp, width=5, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                   command=lambda: self._apply_style(c, {'line_spacing': round(float(v_lsp.get()), 2)}, mark_undo=True)).pack(side='left')

        # M. Vị trí X/Y, Chiều rộng %, Điểm neo (§15)
        r_xy = tk.Frame(f, bg=p['main_panel_bg'])
        r_xy.pack(fill='x', pady=(0, 6))
        tk.Label(r_xy, text='Vị trí', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        tk.Label(r_xy, text='X', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 3))
        v_x = tk.IntVar(value=int(st.get('x', 50)))
        tk.Spinbox(r_xy, from_=0, to=100, textvariable=v_x, width=4, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                   command=lambda: self._apply_style(c, {'x': int(v_x.get())}, mark_undo=True)).pack(side='left', padx=(0, 8))
        tk.Label(r_xy, text='Y', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 3))
        v_y = tk.IntVar(value=int(st.get('y', 82)))
        tk.Spinbox(r_xy, from_=0, to=100, textvariable=v_y, width=4, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                   command=lambda: self._apply_style(c, {'y': int(v_y.get())}, mark_undo=True)).pack(side='left')

        r_bw = tk.Frame(f, bg=p['main_panel_bg'])
        r_bw.pack(fill='x', pady=(0, 6))
        tk.Label(r_bw, text='Chiều rộng', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        v_bw = tk.IntVar(value=int(st.get('box_w', 90)))
        sc_bw = ttk.Scale(r_bw, from_=20, to=100, variable=v_bw, orient='horizontal',
                          command=lambda v: self._live_drag(c, 'box_w', int(round(float(v)))))
        sc_bw.pack(side='left', fill='x', expand=True, padx=(0, 5))
        sc_bw.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, 'box_w'))
        sc_bw.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, 'box_w', int(v_bw.get())))
        tk.Label(r_bw, text=f'{v_bw.get()}%', width=4, bg=p['input_bg'], fg=p['text_primary'],
                 font=('Segoe UI', -10), pady=2).pack(side='left')

        # Điểm neo: [ Trên ] [ Giữa ] [ Dưới ]
        r_va = tk.Frame(f, bg=p['main_panel_bg'])
        r_va.pack(fill='x', pady=(0, 6))
        tk.Label(r_va, text='Điểm neo', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        cur_va = st.get('v_anchor', 'bottom')
        for va_k, va_l in [('top', 'Trên'), ('middle', 'Giữa'), ('bottom', 'Dưới')]:
            is_va = (cur_va == va_k)
            tk.Button(
                r_va, text=va_l,
                command=lambda k0=va_k: self._apply_style(c, {'v_anchor': k0}, mark_undo=True, redraw_panel=True),
                bg=p['accent'] if is_va else p['card_bg'],
                fg=p['active_button_text'] if is_va else p['text_primary'],
                bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', fill='x', expand=True, padx=1)

        # Quick center / reset row
        r_q = tk.Frame(f, bg=p['main_panel_bg'])
        r_q.pack(fill='x', pady=(2, 2))
        tk.Button(r_q, text='Căn giữa (50%, 82%)',
                  command=lambda: self._apply_style(c, {'x': 50, 'y': 82, 'angle': 0}, mark_undo=True, redraw_panel=True),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=4, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='left', fill='x', expand=True, padx=(0, 3))
        tk.Button(r_q, text='Đặt lại', command=self._reset_format,
                  bg=p['card_bg'], fg=p['text_secondary'], bd=0, pady=4, padx=10, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='right')

    # =========================================================================
    # TAB 3: HIỆU ỨNG VĂN BẢN CHUYÊN NGHIỆP (40 Hiệu ứng, 8 Preset, Hover & Wheel)
    # =========================================================================
    def _stop_fx_preview(self, restore=True):
        tok = getattr(self, '_fx_hover_tok', None)
        if tok:
            try:
                self.after_cancel(tok)
            except Exception:
                pass
            self._fx_hover_tok = None
        anim_tok = getattr(self, '_fx_anim_tok', None)
        if anim_tok:
            try:
                self.after_cancel(anim_tok)
            except Exception:
                pass
            self._fx_anim_tok = None
        card_tok = getattr(self, '_fx_card_anim_tok', None)
        if card_tok:
            try:
                self.after_cancel(card_tok)
            except Exception:
                pass
            self._fx_card_anim_tok = None
        # Restore hovered card back to its static hero frame cleanly
        active_card = getattr(self, '_fx_card_anim_target', None)
        self._fx_card_anim_target = None
        if active_card is not None:
            lbl_w, hero_ph = active_card
            try:
                if lbl_w.winfo_exists():
                    lbl_w.configure(image=hero_ph)
                    lbl_w._cur_ph = hero_ph
            except Exception:
                pass
        if restore and getattr(self, '_fx_hover_orig', None) is not None:
            cl, old_fx = self._fx_hover_orig
            self._fx_hover_orig = None
            if cl is not None:
                cl['style']['effect'] = old_fx
                if hasattr(self.ui, '_render_subtitle_overlay_live'):
                    self.ui._render_subtitle_overlay_live()

    def _play_fx_preview(self, c):
        """Play a smooth 1.6s live animation preview directly on Player (hiding selection handles during preview)."""
        self._stop_fx_preview(restore=False)
        if not c:
            return
        orig_at = int(getattr(self.ui, 'at', 0))
        a_ms = int(c.get('a', 0))
        dur = max(400, min(1800, int(c.get('b', a_ms + 1500) - a_ms)))
        t0 = __import__('time').perf_counter()
        orig_sel = self.ui.sel
        self.ui.sel = None  # Hide selection handles during preview (§10)

        def _tick():
            if not self.winfo_exists():
                return
            el_ms = (__import__('time').perf_counter() - t0) * 1000.0
            if el_ms >= dur:
                self._fx_anim_tok = None
                self.ui.at = orig_at
                self.ui.sel = orig_sel
                if hasattr(self.ui, '_render_subtitle_overlay_live'):
                    self.ui._render_subtitle_overlay_live()
                return
            self.ui.at = a_ms + int(el_ms)
            if hasattr(self.ui, '_render_subtitle_overlay_live'):
                self.ui._render_subtitle_overlay_live()
            self._fx_anim_tok = self.after(33, _tick)

        _tick()

    def _render_effects_tab(self, f, c, p):
        import text_effects_engine as TE
        from PIL import ImageTk

        self._stop_fx_preview(restore=False)
        if not c:
            card = tk.Frame(f, bg=p['secondary_panel_bg'], padx=12, pady=14)
            card.pack(fill='x', pady=(4, 8))
            tk.Label(card, text='Hiệu ứng văn bản', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                     font=('Segoe UI Semibold', -12)).pack(pady=(0, 4))
            tk.Label(card, text='Chọn văn bản hoặc thêm văn bản để áp dụng hiệu ứng.',
                     bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10),
                     wraplength=245, justify='center').pack(pady=(0, 10))
            tk.Button(card, text='+ Thêm văn bản (T1)', command=self._add_text_at_playhead,
                      bg=p['accent'], fg=p['active_button_text'], activebackground=p['accent_hover'],
                      bd=0, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(fill='x', pady=2)
            tk.Button(card, text='+ Thêm phụ đề (S2)', command=self._add_sub_at_playhead,
                      bg=p['card_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
                      bd=0, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(fill='x', pady=2)
            return

        st = c['style']
        cur_eid = TE.resolve_effect_id(st.get('effect', 'none'))

        # 1. Header: HIỆU ỨNG CHỮ + [+ Thêm T1]
        top_r = tk.Frame(f, bg=p['main_panel_bg'])
        top_r.pack(fill='x', pady=(0, 6))
        tk.Label(top_r, text='HIỆU ỨNG CHỮ', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')
        tk.Button(top_r, text='+ Thêm', command=self._add_text_at_playhead,
                  bg=p['accent'], fg=p['active_button_text'], activebackground=p['accent_hover'],
                  bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

        # 2. Top "Không hiệu ứng" button (§02)
        is_none = (cur_eid == 'none')
        tk.Button(
            f, text=('✓  Không hiệu ứng' if is_none else 'Không hiệu ứng'),
            command=lambda: self._clear_fx(c),
            bg=p['active_bg'] if is_none else p['card_bg'],
            fg=p['accent'] if is_none else p['text_secondary'],
            activebackground=p['hover_bg'], highlightbackground=p['accent'] if is_none else p['border_primary'],
            highlightthickness=1, bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10),
        ).pack(fill='x', pady=(0, 6))

        # 3. Exact 2-Column x 5-Row Premium 10 Effects Grid (Real Unified Engine Hero + 1.5s Hover Loop!)
        items = list(TE.PREMIUM_EFFECT_CATALOG)
        grid = tk.Frame(f, bg=p['main_panel_bg'])
        grid.pack(fill='x', pady=(0, 8))
        grid.columnconfigure(0, weight=1, uniform='fxcol')
        grid.columnconfigure(1, weight=1, uniform='fxcol')
        self._fx_card_photos = []
        # Stop card animations automatically if tab is hidden / unmapped (§8)
        grid.bind('<Unmap>', lambda _e: self._stop_fx_preview(restore=True))
        grid.bind('<Destroy>', lambda _e: self._stop_fx_preview(restore=False))

        for idx, fx_item in enumerate(items):
            eid = fx_item['id']
            is_sel = (eid == cur_eid)
            card_bg = p['card_bg']
            bd_col = p['accent'] if is_sel else p['border_primary']
            bd_w = 2 if is_sel else 1

            card = tk.Frame(grid, bg=card_bg, highlightbackground=bd_col, highlightcolor=bd_col,
                            highlightthickness=bd_w, cursor='hand2')
            card.grid(row=idx // 2, column=idx % 2, sticky='nsew', padx=4, pady=4)

            pil_th = TE.render_effect_thumbnail_pil(eid, w=134, h=52, bg_hex=card_bg, text='TunVN', accent_hex=p['accent'])
            ph = ImageTk.PhotoImage(pil_th)
            self._fx_card_photos.append(ph)

            lbl_img = tk.Label(card, image=ph, bg=card_bg, bd=0, cursor='hand2')
            lbl_img._cur_ph = ph
            lbl_img.pack(fill='x', padx=2, pady=(4, 0))
            lbl_nm = tk.Label(card, text=fx_item['short'], bg=card_bg,
                              fg=p['accent'] if is_sel else p['text_secondary'],
                              font=('Segoe UI Semibold' if is_sel else 'Segoe UI', -10), pady=3)
            lbl_nm.pack(fill='x')
            if is_sel:
                tk.Label(card, text='✓', bg=p['accent'], fg=p['active_button_text'],
                         font=('Segoe UI Bold', -9), padx=4, pady=0).place(relx=1.0, x=-5, y=5, anchor='ne')

            def _on_enter(_ev, eid0=eid, cd=card, sel0=is_sel, li=lbl_img, hero_ph=ph, cbg=card_bg, acc=p['accent']):
                if not sel0:
                    cd.configure(highlightbackground=acc, highlightthickness=1)
                self._stop_fx_preview(restore=False)
                if getattr(self, '_fx_hover_orig', None) is None:
                    self._fx_hover_orig = (c, c['style'].get('effect', 'none'))
                # Start 1.5s looping live card animation using the real unified Text Effects Engine (§4, §7, §8)
                self._fx_card_anim_target = (li, hero_ph)
                t_start = __import__('time').perf_counter()

                def _card_tick():
                    if not li.winfo_exists() or getattr(self, '_fx_card_anim_target', None) is None:
                        self._fx_card_anim_tok = None
                        return
                    el_ms = ((__import__('time').perf_counter() - t_start) * 1000.0) % 1500.0
                    frm = TE.render_effect_preview_frame_pil(
                        eid0, local_ms=el_ms, clip_dur_ms=1500, w=134, h=52,
                        bg_hex=cbg, text='TunVN', accent_hex=acc,
                    )
                    fph = ImageTk.PhotoImage(frm)
                    li.configure(image=fph)
                    li._cur_ph = fph
                    self._fx_card_anim_tok = self.after(55, _card_tick)

                _card_tick()

                def _apply_hover():
                    self._fx_hover_tok = None
                    c['style']['effect'] = eid0
                    if hasattr(self.ui, '_render_subtitle_overlay_live'):
                        self.ui._render_subtitle_overlay_live(dragging_clip=c)
                self._fx_hover_tok = self.after(95, _apply_hover)

            def _on_leave(_ev, cd=card, sel0=is_sel):
                # Ignore internal Enter/Leave between card container and child labels
                try:
                    wx, wy = cd.winfo_pointerxy()
                    under = cd.winfo_containing(wx, wy)
                    if under is not None and (under is cd or str(under).startswith(str(cd) + '.')):
                        return
                except Exception:
                    pass
                if not sel0:
                    cd.configure(highlightbackground=p['border_primary'], highlightthickness=1)
                self._stop_fx_preview(restore=True)

            def _on_click(_ev, eid0=eid):
                self._fx_hover_orig = None
                self._stop_fx_preview(restore=False)
                self._apply_style(c, {'effect': eid0}, mark_undo=True, redraw_panel=True)

            for w_b in (card, lbl_img, lbl_nm):
                w_b.bind('<Enter>', _on_enter)
                w_b.bind('<Leave>', _on_leave)
                w_b.bind('<Button-1>', _on_click)

        # 4. ĐIỀU CHỈNH HIỆU ỨNG (only sliders relevant to active effect + quick speed & direction marks §5)
        fx_meta = TE.EFFECT_BY_ID.get(cur_eid, {})
        param_keys = fx_meta.get('params', ())
        if param_keys:
            self._divider(f, pady=4)
            tk.Label(f, text='ĐIỀU CHỈNH HIỆU ỨNG', bg=p['main_panel_bg'], fg=p['text_muted'],
                     font=('Segoe UI Semibold', -9), anchor='w').pack(fill='x', pady=(0, 3))
            if 'fx_angle' in param_keys:
                dir_r = tk.Frame(f, bg=p['main_panel_bg'])
                dir_r.pack(fill='x', pady=(0, 4))
                cur_ang = int(round(float(st.get('fx_angle', 90 if cur_eid == 'smooth_slide' else 45)))) % 360
                for d_lbl, d_ang in (('↑ Lên', 90), ('↓ Xuống', 270), ('← Trái', 0), ('→ Phải', 180)):
                    on_d = abs(cur_ang - d_ang) <= 10
                    tk.Button(
                        dir_r, text=d_lbl,
                        command=lambda a0=d_ang: self._apply_style(c, {'fx_angle': a0}, mark_undo=True, redraw_panel=True),
                        bg=p['accent'] if on_d else p['card_bg'],
                        fg=p['active_button_text'] if on_d else p['text_secondary'],
                        bd=0, padx=3, pady=2, cursor='hand2', font=('Segoe UI Semibold' if on_d else 'Segoe UI', -9),
                    ).pack(side='left', fill='x', expand=True, padx=1)
            if 'fx_speed' in param_keys:
                sp_r = tk.Frame(f, bg=p['main_panel_bg'])
                sp_r.pack(fill='x', pady=(0, 4))
                cur_sp = round(float(st.get('fx_speed', 1.0)), 2)
                for mk in TE.SPEED_PRESET_MARKS:
                    on_s = abs(cur_sp - mk) < 0.03
                    tk.Button(
                        sp_r, text=f'{mk:g}×',
                        command=lambda m0=mk: self._apply_style(c, {'fx_speed': m0}, mark_undo=True, redraw_panel=True),
                        bg=p['accent'] if on_s else p['card_bg'],
                        fg=p['active_button_text'] if on_s else p['text_secondary'],
                        bd=0, padx=3, pady=2, cursor='hand2', font=('Segoe UI Semibold' if on_s else 'Segoe UI', -9),
                    ).pack(side='left', fill='x', expand=True, padx=1)

            for pk in param_keys:
                pm = TE.PARAM_META[pk]
                cur_val = float(st.get(pk, pm['default']))
                row = tk.Frame(f, bg=p['main_panel_bg'])
                row.pack(fill='x', pady=2)
                tk.Label(row, text=pm['label'], width=11, anchor='w', bg=p['main_panel_bg'],
                         fg=p['text_secondary'], font=('Segoe UI', -9)).pack(side='left')
                var = tk.DoubleVar(value=cur_val)
                val_lbl = tk.Label(row, text=pm['fmt'].format(cur_val), width=6, bg=p['input_bg'],
                                   fg=p['text_primary'], font=('Segoe UI Semibold', -9), pady=2)

                def _step_val(delta, k0=pk, pm0=pm, vr=var, vl=val_lbl):
                    nv = max(pm0['min'], min(pm0['max'], round(float(vr.get()) + delta, 2)))
                    vr.set(nv)
                    vl.configure(text=pm0['fmt'].format(nv))
                    self._apply_style(c, {k0: nv}, mark_undo=True, redraw_panel=False)

                tk.Button(row, text='−', command=lambda s=pm['step'], fn=_step_val: fn(-s), bg=p['card_bg'],
                          fg=p['text_primary'], bd=0, width=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=(0, 2))

                def _on_sc(v, k0=pk, pm0=pm, vl=val_lbl):
                    fv = round(float(v), 2)
                    vl.configure(text=pm0['fmt'].format(fv))
                    self._live_drag(c, k0, fv)

                sc = ttk.Scale(row, from_=pm['min'], to=pm['max'], variable=var, orient='horizontal', command=_on_sc)
                sc.pack(side='left', fill='x', expand=True, padx=2)
                tk.Button(row, text='+', command=lambda s=pm['step'], fn=_step_val: fn(s), bg=p['card_bg'],
                          fg=p['text_primary'], bd=0, width=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=(2, 3))
                val_lbl.pack(side='left')
                sc.bind('<ButtonPress-1>', lambda _e, k0=pk: self._begin_drag(c, k0))
                sc.bind('<ButtonRelease-1>', lambda _e, k0=pk, vr=var: self._commit_drag(c, k0, round(float(vr.get()), 2)))

                def _on_wheel(ev, k0=pk, pm0=pm, vr=var, vl=val_lbl):
                    # Require Ctrl + MouseWheel to adjust parameter; normal wheel scrolls panel (§7)
                    if not (int(getattr(ev, 'state', 0) or 0) & 0x0004):
                        return None
                    direction = 1 if ev.delta > 0 else -1
                    if ev.state & 0x0001:  # Ctrl+Shift: fine step
                        step_u = 0.01 if k0 == 'fx_speed' else max(0.01, pm0['step'] * 0.25)
                    else:
                        step_u = pm0['step']
                    nv = max(pm0['min'], min(pm0['max'], round(float(vr.get()) + direction * step_u, 2)))
                    vr.set(nv)
                    vl.configure(text=pm0['fmt'].format(nv))
                    self._apply_style(c, {k0: nv}, mark_undo=True, redraw_panel=False)
                    return 'break'

                def _on_dbl(_ev, k0=pk, pm0=pm, vr=var, vl=val_lbl):
                    vr.set(pm0['default'])
                    vl.configure(text=pm0['fmt'].format(pm0['default']))
                    self._apply_style(c, {k0: pm0['default']}, mark_undo=True, redraw_panel=False)
                    return 'break'

                for w_wh in (sc, val_lbl):
                    w_wh.bind('<MouseWheel>', _on_wheel)
                    w_wh.bind('<Double-Button-1>', _on_dbl)

        # 5. Action Bar: [▶ Xem thử] [Sao chép] [Dán] [Đặt lại] [Xóa FX] (§14)
        act_r = tk.Frame(f, bg=p['main_panel_bg'])
        act_r.pack(fill='x', pady=(8, 4))
        for txt, fn, is_acc in (
            ('▶ Xem thử', lambda: self._play_fx_preview(c), True),
            ('Sao chép', lambda: self._copy_fx(c), False),
            ('Dán', lambda: self._paste_fx(c), False),
            ('Đặt lại', lambda: self._reset_fx(c), False),
            ('Xóa FX', lambda: self._clear_fx(c), False),
        ):
            tk.Button(
                act_r, text=txt, command=fn,
                bg=p['card_bg'], fg=p['accent'] if is_acc else p['text_primary'],
                activebackground=p['hover_bg'], bd=0, padx=6, pady=4, cursor='hand2',
                font=('Segoe UI Semibold' if is_acc else 'Segoe UI', -9),
            ).pack(side='left', fill='x', expand=True, padx=1)

        # 6. Scope Selector: Áp dụng cho [ Đối tượng hiện tại ▼ ] (§14)
        self._render_scope_row(f, p)

    # =========================================================================
    # FLOATING 10-FONT VISUAL DROPDOWN WITH HOVER LIVE PREVIEW (§07–§08)
    # =========================================================================
    def _close_font_popup(self, restore=True):
        if restore and self._hover_restore is not None:
            cl, old_f = self._hover_restore
            self._hover_restore = None
            if cl is not None:
                cl['style']['font'] = old_f
                self.ui._draw_overlays(dragging_clip=cl)
        if self._font_popup is not None:
            try:
                self._font_popup.destroy()
            except Exception:
                pass
            self._font_popup = None

    def _toggle_font_popup(self, c, cur_font):
        if self._font_popup is not None:
            self._close_font_popup(restore=True)
            return
        p = self.tm.colors
        pop = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        pop.overrideredirect(True)
        pop.attributes('-topmost', True)
        self._font_popup = pop
        self._hover_restore = (c, cur_font) if c is not None else None

        bx = self._font_btn.winfo_rootx()
        by = self._font_btn.winfo_rooty() + self._font_btn.winfo_height() + 2
        bw = max(246, self._font_btn.winfo_width())
        n_fonts = len(font_manager.CURATED_10_FONTS)
        bh = min(460, n_fonts * 38 + 12)
        sh = self.ui.r.winfo_screenheight()
        if by + bh > sh - 24:
            by = max(24, self._font_btn.winfo_rooty() - bh - 4)
        pop.geometry(f'{bw}x{bh}+{bx}+{by}')

        outer = tk.Frame(pop, bg=p['modal_bg'],
                         highlightthickness=1, highlightbackground=p['border_primary'])
        outer.pack(fill='both', expand=True)

        cv = tk.Canvas(outer, bg=p['modal_bg'], bd=0, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient='vertical', command=cv.yview)
        frame = tk.Frame(cv, bg=p['modal_bg'], padx=4, pady=4)
        win_id = cv.create_window((0, 0), window=frame, anchor='nw')
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)

        frame.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(win_id, width=e.width))

        def _on_wheel(ev):
            cv.yview_scroll(int(-1 * (ev.delta / 120)), 'units')
            return 'break'

        pop.bind('<MouseWheel>', _on_wheel)
        cv.bind('<MouseWheel>', _on_wheel)

        cur_low = (cur_font or '').strip().lower()
        pop._photos = []
        img_w = max(180, bw - 26)
        for fn in font_manager.CURATED_10_FONTS:
            is_sel = (fn.lower() == cur_low)
            row_bg = p['accent_bg'] if is_sel else p['modal_bg']
            ph = font_manager.render_font_name_photo(
                fn, w=img_w, h=36, bg_hex=row_bg, fg_hex=p['text_primary'],
                selected=is_sel, accent_hex=p['accent'],
            )
            pop._photos.append(ph)

            def _on_enter(_e, f_name=fn):
                if c is not None:
                    c['style']['font'] = f_name
                    self.ui._draw_overlays(dragging_clip=c)

            def _on_pick(f_name=fn):
                self._hover_restore = None
                self._close_font_popup(restore=False)
                # Keep valid weight for new family
                wts = font_manager.get_font_weights(f_name)
                cur_w = (c['style'] if c else self.ui.default_sub_style).get('weight', 'Black')
                new_w = cur_w if cur_w in wts else ('Black' if 'Black' in wts else ('ExtraBold' if 'ExtraBold' in wts else ('Bold' if 'Bold' in wts else wts[0])))
                self._apply_style(c, {'font': f_name, 'weight': new_w}, mark_undo=True, redraw_panel=True)
                self.ui.inspector()

            btn = tk.Button(
                frame, image=ph, command=_on_pick, bg=row_bg, activebackground=p['hover_bg'],
                bd=0, relief='flat', cursor='hand2', anchor='w',
            )
            btn.pack(fill='x', pady=1)
            btn.bind('<Enter>', _on_enter)
            btn.bind('<MouseWheel>', _on_wheel)

        pop.bind('<Escape>', lambda _e: self._close_font_popup(restore=True))
        pop.bind('<FocusOut>', lambda _e: self.after(80, lambda: self._close_font_popup(restore=True) if self._font_popup and not self._font_popup.focus_displayof() else None))
        pop.focus_set()

    def _pick_swatch(self, c, key, hx):
        if hx not in self._recent_colors:
            self._recent_colors = ([hx] + self._recent_colors)[:8]
        self._apply_style(c, {key: hx}, mark_undo=True, redraw_panel=True)

    def _open_color_dialog(self, c, key):
        cur = (c['style'] if c else self.ui.default_sub_style).get(key, '#FFFFFF')
        col = colorchooser.askcolor(cur, parent=self.ui.r)[1]
        if col:
            self._pick_swatch(c, key, col)
