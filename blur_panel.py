"""DM Tun VN • DM Smart Blur Panel (Professional Subtitle Blur Editor).
- Synced 100% with ThemeManager & DM Tun VN visual language
- 4-Tab Bar: [ Làm mờ ] [ Khảm ô ] [ Phủ màu ] [ Vá nền ]
- 2-Column Cached Thumbnail Library (Gaussian, Box Blur, Theo hướng, Chuyển sắc, Thông minh, Mờ nền)
- Real-time ROI live Canvas preview during slider drag (ZERO Player stop, ZERO FFmpeg restart, single Undo on release)
- Per-edge 4-way Feather link, 4 Shapes, 10 Smart Presets, Keyframes, Region Manager, Before/After compare."""
from copy import deepcopy
import tkinter as tk
from tkinter import colorchooser, simpledialog, ttk
from PIL import ImageTk

import blur_engine as BE
from studio_core import subtitles


class _BlurPillToggle(tk.Canvas):
    def __init__(self, parent, var, command, tm):
        p = tm.colors
        super().__init__(parent, width=36, height=18, bg=p['main_panel_bg'], highlightthickness=0, bd=0, cursor='hand2')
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
        self.create_oval(19, 1, 35, 17, fill=fill, outline=bd, width=1)
        self.create_rectangle(9, 1, 27, 17, fill=fill, outline=fill)
        kx = 27 if on else 9
        self.create_oval(kx - 6, 3, kx + 6, 15, fill='#FFFFFF', outline='')


class SmartBlurPanel(tk.Frame):
    """DM Tun VN • Professional 'Che phụ đề gốc' (DM Smart Blur) Sidebar Panel."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(parent, bg=p['main_panel_bg'])
        self._bg_role = 'main_panel_bg'
        self.tm.register(self, bg='main_panel_bg')

        self._thumb_refs = []
        self._drag_origin = {}
        self._adv_perf_open = False
        self._unit_px = False
        self._backends = BE.detect_blur_backends()
        self._v_enabled = tk.BooleanVar(value=True)

        # ---------- FIXED HEADER (§01) ----------
        hdr = tk.Frame(self, bg=p['main_panel_bg'], padx=10, pady=8)
        hdr.pack(fill='x')
        tk.Label(hdr, text='Che phụ đề gốc', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')

        self._hdr_toggle = _BlurPillToggle(hdr, self._v_enabled, self._toggle_active_enabled, self.tm)
        self._hdr_toggle.pack(side='right', padx=(6, 0))
        for ic, tip, fn in [
            ('⤡', 'Thu gọn panel', lambda: self._resize_panel(265)),
            ('↺', 'Khôi phục mặc định', self._reset_clip),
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

        # ---------- 4-TAB BAR (§01) ----------
        self._tab_bar = tk.Frame(self, bg=p['main_panel_bg'], padx=6)
        self._tab_bar.pack(fill='x')
        self._tab_btns = {}
        self._tab_lines = {}
        for t_key, t_lbl in BE.COVER_TABS:
            col = tk.Frame(self._tab_bar, bg=p['main_panel_bg'])
            col.pack(side='left', fill='x', expand=True)
            btn = tk.Button(col, text=t_lbl, command=lambda k=t_key: self._select_mode(k),
                            bg=p['main_panel_bg'], fg=p['text_secondary'],
                            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                            bd=0, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11))
            btn.pack(fill='x')
            line = tk.Frame(col, bg=p['divider'], height=2)
            line.pack(fill='x')
            self._tab_btns[t_key] = btn
            self._tab_lines[t_key] = line

        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # ---------- SCROLLABLE BODY ----------
        wrap = tk.Frame(self, bg=p['main_panel_bg'])
        wrap.pack(fill='both', expand=True)
        cv = tk.Canvas(wrap, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, orient='vertical', command=cv.yview)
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

        self.render()

    def _resize_panel(self, w):
        try:
            self.ui.work.paneconfigure(self.ui.lib, width=max(265, min(420, int(w))))
        except Exception:
            pass

    def _active_blur(self):
        c = self.ui.current()
        if c and c.get('k') == 'C1':
            return BE.ensure_blur_defaults(c)
        c1s = subtitles(self.ui.m, 'C1')
        if c1s:
            return BE.ensure_blur_defaults(c1s[0])
        return None

    def _ensure_blur_clip(self):
        c = self._active_blur()
        if c is not None:
            return c
        return self._add_region()

    def _add_region(self):
        c1s = subtitles(self.ui.m, 'C1')
        idx = len(c1s) + 1
        d = BE.default_blur_params()
        dur = max(3000, int(self.ui.m.get('dur', 10000)))
        self.ui.mark(('add_c1', idx))
        import studio_core as C
        c = C.clip('C1', 0, dur, f'Vùng che {idx:02d}', x=7.0, y=78.0, w=86.0, h=12.0, **d)
        self.ui.m['clips'].append(c)
        if 'C1' in self.ui.m.get('hidden', []):
            self.ui.m['hidden'].remove('C1')
        if getattr(self.ui, 'compact', False) and hasattr(self.ui, 'expand_tracks'):
            self.ui.expand_tracks()
        self.ui.choose(c, False, False)
        self.ui.draw()
        self.ui._render_blur_live(dragging=False)
        self.render()
        return c

    def _toggle_active_enabled(self):
        c = self._active_blur()
        if not c:
            return
        self.ui.mark(('c1_en', c['id']))
        c['enabled'] = bool(self._v_enabled.get())
        self.ui._render_blur_live(dragging=False)
        self.ui.draw()

    def _select_mode(self, mode_key):
        c = self._ensure_blur_clip()
        self.ui.mark(('c1_mode', c['id']))
        c['mode'] = mode_key
        c['blur'] = (mode_key != 'solid')
        self.ui._render_blur_live(dragging=False)
        self.render()

    def _reset_clip(self):
        c = self._active_blur()
        if not c:
            return
        self.ui.mark(('c1_reset', c['id']))
        d = BE.default_blur_params()
        c.update(d)
        c.update(x=7.0, y=78.0, w=86.0, h=12.0)
        self.ui._render_blur_live(dragging=False)
        self.render()

    def _begin_drag(self, c, key):
        self._drag_origin[key] = deepcopy(c.get(key))

    def _live_drag(self, c, key, val):
        c[key] = val
        # Live ROI Preview ONLY (<4ms, ZERO Player stop, ZERO FFmpeg restart!)
        self.ui._render_blur_live(dragging=True)

    def _commit_drag(self, c, key, val):
        orig = self._drag_origin.pop(key, None)
        if orig is not None and orig != val:
            c[key] = orig
            self.ui.mark(('c1_drag', c['id'], key))
        c[key] = val
        self.ui._render_blur_live(dragging=False)

    def _set_prop(self, c, changes, redraw=False):
        self.ui.mark(('c1_prop', c['id']))
        c.update(changes)
        self.ui._render_blur_live(dragging=False)
        if redraw:
            self.render()

    def _style_tabs(self, active_mode):
        p = self.tm.colors
        for k, btn in self._tab_btns.items():
            on = (k == active_mode)
            btn.configure(
                bg=p['accent_bg'] if on else p['main_panel_bg'],
                fg=p['accent'] if on else p['text_secondary'],
            )
            self._tab_lines[k].configure(bg=p['accent'] if on else p['divider'])

    def sync_from_selection(self):
        self.render()

    def render(self):
        y_prev = self._cv.yview()[0] if hasattr(self, '_cv') else 0.0
        for w in self.inner.winfo_children():
            w.destroy()
        self._thumb_refs = []
        p = self.tm.colors
        f = self.inner
        c = self._active_blur()

        active_mode = c.get('mode', 'blur') if c else 'blur'
        self._style_tabs(active_mode)
        self._v_enabled.set(bool(c.get('enabled', True)) if c else False)
        self._hdr_toggle._draw()

        if c is None:
            card = tk.Frame(f, bg=p['secondary_panel_bg'], padx=12, pady=16)
            card.pack(fill='x', pady=(4, 8))
            tk.Label(card, text='Chưa có vùng che phụ đề', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                     font=('Segoe UI Semibold', -13)).pack()
            tk.Label(card, text='Thêm vùng làm mờ hoặc vẽ trực tiếp lên khung video.',
                     bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10),
                     wraplength=240, justify='center').pack(pady=(4, 10))
            tk.Button(card, text='+ Thêm vùng che phụ đề', command=self._add_region,
                      bg=p['accent'], fg=p['active_button_text'], bd=0, pady=7, cursor='hand2',
                      font=('Segoe UI Semibold', -11)).pack(fill='x', pady=2)
            tk.Button(card, text='Vẽ vùng trực tiếp trên Player', command=self.ui.draw_blur,
                      bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=6, cursor='hand2',
                      font=('Segoe UI', -10)).pack(fill='x', pady=2)
            return

        # ---------- SCOPE & PRESET BAR (§13, §14) ----------
        r_sc = tk.Frame(f, bg=p['main_panel_bg'])
        r_sc.pack(fill='x', pady=(0, 5))
        tk.Label(r_sc, text='Phạm vi', width=8, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        v_sc = tk.StringVar(value=c.get('time_scope', 'Toàn bộ clip'))
        cb_sc = ttk.Combobox(r_sc, textvariable=v_sc, values=list(BE.TIME_SCOPES), state='readonly')
        cb_sc.pack(side='left', fill='x', expand=True)
        cb_sc.bind('<<ComboboxSelected>>', lambda _e: self._apply_time_scope(c, v_sc.get()))

        r_pr = tk.Frame(f, bg=p['main_panel_bg'])
        r_pr.pack(fill='x', pady=(0, 6))
        tk.Label(r_pr, text='Mẫu nhanh', width=8, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        user_pr = BE.load_user_presets()
        all_pr = list(BE.SMART_PRESETS.keys()) + list(user_pr.keys())
        v_pr = tk.StringVar(value='Mờ tiêu chuẩn')
        cb_pr = ttk.Combobox(r_pr, textvariable=v_pr, values=all_pr, state='readonly')
        cb_pr.pack(side='left', fill='x', expand=True, padx=(0, 4))

        def _on_preset(_e=None):
            nm = v_pr.get()
            spec = BE.SMART_PRESETS.get(nm) or user_pr.get(nm)
            if spec:
                self._set_prop(c, spec, redraw=True)
                self.ui.status(f'Đã áp dụng mẫu che sub: {nm}')
        cb_pr.bind('<<ComboboxSelected>>', _on_preset)

        def _save_pr():
            nm = simpledialog.askstring('Lưu mẫu Che Sub', 'Tên mẫu cá nhân:', parent=self.ui.r)
            if nm and nm.strip():
                BE.save_user_preset(nm.strip(), c)
                self.ui.status(f'Đã lưu mẫu "{nm.strip()}"')
                self.render()
        tk.Button(r_pr, text='+', command=_save_pr, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=7, pady=3, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='left')

        # ---------- TAB-SPECIFIC CONTROLS ----------
        if active_mode == 'blur':
            self._render_blur_library_and_sliders(f, c, p)
        elif active_mode == 'mosaic':
            self._render_mosaic_controls(f, c, p)
        elif active_mode == 'solid':
            self._render_solid_controls(f, c, p)
        else:
            self._render_inpaint_controls(f, c, p)

        tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=6)

        # ---------- SHAPE SELECTOR (§09) ----------
        r_sh = tk.Frame(f, bg=p['main_panel_bg'])
        r_sh.pack(fill='x', pady=(0, 6))
        tk.Label(r_sh, text='Hình dạng', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        cur_sh = c.get('shape', 'rounded_rect')
        for sk, sl in BE.SHAPES:
            on = (sk == cur_sh)
            tk.Button(r_sh, text=sl, command=lambda k0=sk: self._set_prop(c, {'shape': k0}, redraw=True),
                      bg=p['accent'] if on else p['card_bg'],
                      fg=p['active_button_text'] if on else p['text_primary'],
                      bd=0, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True, padx=1)

        # ---------- POSITION & SIZE + KEYFRAME (§12, §15) ----------
        r_ph = tk.Frame(f, bg=p['main_panel_bg'])
        r_ph.pack(fill='x', pady=(0, 4))
        tk.Label(r_ph, text='Vị trí & kích thước', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        tk.Button(r_ph, text='px' if self._unit_px else '%',
                  command=lambda: (setattr(self, '_unit_px', not self._unit_px), self.render()),
                  bg=p['card_bg'], fg=p['text_secondary'], bd=0, padx=6, pady=1, cursor='hand2',
                  font=('Segoe UI', -9)).pack(side='right', padx=(4, 0))
        tk.Button(r_ph, text='◆ +KF', command=lambda: self._add_kf_all(c),
                  bg=p['accent_bg'], fg=p['accent'], bd=0, padx=7, pady=1, cursor='hand2',
                  font=('Segoe UI Semibold', -9)).pack(side='right')

        cw, ch = self.ui._current_canvas_dims()
        r_xy = tk.Frame(f, bg=p['main_panel_bg']); r_xy.pack(fill='x', pady=2)
        self._coord_field(r_xy, c, 'x', 'X', cw)
        self._coord_field(r_xy, c, 'y', 'Y', ch)
        r_wh = tk.Frame(f, bg=p['main_panel_bg']); r_wh.pack(fill='x', pady=2)
        self._coord_field(r_wh, c, 'w', 'W', cw)
        self._coord_field(r_wh, c, 'h', 'H', ch)

        # Quick align row
        r_qa = tk.Frame(f, bg=p['main_panel_bg']); r_qa.pack(fill='x', pady=(4, 5))
        for lbl, fn in [
            ('Căn giữa', lambda: self._set_prop(c, {'x': round((100.0 - float(c['w'])) / 2.0, 2)}, redraw=True)),
            ('Phủ ngang', lambda: self._set_prop(c, {'x': 0.0, 'w': 100.0}, redraw=True)),
            ('Khớp sub', lambda: self._fit_to_subtitle(c)),
        ]:
            tk.Button(r_qa, text=lbl, command=fn, bg=p['card_bg'], fg=p['text_primary'],
                      bd=0, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', fill='x', expand=True, padx=1)

        # Protect Vietnamese subtitle checkbox (§16 — ON by default!)
        v_prot = tk.BooleanVar(value=bool(c.get('protect_vi_sub', True)))
        tk.Checkbutton(
            f, text='Giữ rõ phụ đề dịch', variable=v_prot,
            command=lambda: self._set_prop(c, {'protect_vi_sub': v_prot.get()}),
            bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
            activebackground=p['main_panel_bg'], font=('Segoe UI Semibold', -10),
        ).pack(anchor='w', pady=(2, 4))

        # ---------- REGION MANAGER (§09) ----------
        c1s = subtitles(self.ui.m, 'C1')
        for idx, reg in enumerate(c1s):
            is_sel = (reg['id'] == c['id'])
            rr = tk.Frame(f, bg=p['accent_bg'] if is_sel else p['secondary_panel_bg'], padx=6, pady=4,
                          highlightthickness=1, highlightbackground=p['accent'] if is_sel else p['border_secondary'])
            rr.pack(fill='x', pady=2)
            nm = reg.get('text') or f'Vùng che {idx + 1:02d}'
            lbl_r = tk.Label(rr, text=nm, bg=rr['bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -10), cursor='hand2')
            lbl_r.pack(side='left', fill='x', expand=True)
            lbl_r.bind('<Button-1>', lambda _e, rc=reg: (self.ui.choose(rc, False, False), self.render()))

            tk.Button(rr, text='🗑', command=lambda rc=reg: self._delete_region(rc),
                      bg=rr['bg'], fg=p['status_err'], bd=0, padx=4, cursor='hand2').pack(side='right')
            tk.Button(rr, text='⧉', command=lambda rc=reg: self._dup_region(rc),
                      bg=rr['bg'], fg=p['text_secondary'], bd=0, padx=4, cursor='hand2').pack(side='right')
            tk.Button(rr, text='👁' if reg.get('enabled', True) else '🚫',
                      command=lambda rc=reg: (self._set_prop(rc, {'enabled': not rc.get('enabled', True)}, redraw=True)),
                      bg=rr['bg'], fg=p['text_primary'], bd=0, padx=4, cursor='hand2').pack(side='right')

        # Bottom action buttons: [Đặt lại] [+ Thêm vùng]
        r_bot = tk.Frame(f, bg=p['main_panel_bg'])
        r_bot.pack(fill='x', pady=(6, 6))
        tk.Button(r_bot, text='Đặt lại', command=self._reset_clip, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True, padx=(0, 4))
        tk.Button(r_bot, text='+ Thêm vùng', command=self._add_region, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True, padx=(4, 0))

        # ---------- COLLAPSIBLE PERFORMANCE & BEFORE/AFTER (§19, §20, §22) ----------
        tk.Button(
            f, text=('▾' if self._adv_perf_open else '▸') + '  Hiệu suất, Thiết bị & So sánh',
            command=lambda: (setattr(self, '_adv_perf_open', not self._adv_perf_open), self.render()),
            anchor='w', bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=5, cursor='hand2',
            font=('Segoe UI Semibold', -10),
        ).pack(fill='x', pady=(2, 4))
        if self._adv_perf_open:
            pb = tk.Frame(f, bg=p['secondary_panel_bg'], padx=8, pady=6)
            pb.pack(fill='x', pady=(0, 6))
            r_pq = tk.Frame(pb, bg=p['secondary_panel_bg']); r_pq.pack(fill='x', pady=2)
            tk.Label(r_pq, text='Xem trước:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            v_pq = tk.StringVar(value=c.get('preview_quality', 'Auto'))
            cb_pq = ttk.Combobox(r_pq, textvariable=v_pq, values=list(BE.PREVIEW_QUALITIES), state='readonly')
            cb_pq.pack(side='left', fill='x', expand=True)
            cb_pq.bind('<<ComboboxSelected>>', lambda _e: self._set_prop(c, {'preview_quality': v_pq.get()}))

            r_dv = tk.Frame(pb, bg=p['secondary_panel_bg']); r_dv.pack(fill='x', pady=2)
            tk.Label(r_dv, text='Thiết bị:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            v_dv = tk.StringVar(value=c.get('device', 'Auto'))
            cb_dv = ttk.Combobox(r_dv, textvariable=v_dv, values=self._backends['available_devices'], state='readonly')
            cb_dv.pack(side='left', fill='x', expand=True)
            cb_dv.bind('<<ComboboxSelected>>', lambda _e: self._set_prop(c, {'device': v_dv.get()}))

            r_cmp = tk.Frame(pb, bg=p['secondary_panel_bg']); r_cmp.pack(fill='x', pady=(4, 2))
            b_orig = tk.Button(r_cmp, text='👁 Giữ xem gốc', bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=4, cursor='hand2', font=('Segoe UI', -10))
            b_orig.pack(side='left', fill='x', expand=True, padx=(0, 3))
            b_orig.bind('<ButtonPress-1>', lambda _e: self.ui.set_blur_before_only(True))
            b_orig.bind('<ButtonRelease-1>', lambda _e: self.ui.set_blur_before_only(False))

            v_sp = tk.BooleanVar(value=bool(getattr(self.ui, '_blur_split_compare', False)))
            tk.Checkbutton(r_cmp, text='Chia đôi', variable=v_sp,
                           command=lambda: self.ui.set_blur_split_compare(v_sp.get()),
                           bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                           activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(side='right')

        try:
            self._cv.yview_moveto(y_prev)
        except Exception:
            pass

    # ---------- SUB-RENDERERS ----------
    def _render_blur_library_and_sliders(self, f, c, p):
        tk.Label(f, text='Kiểu làm mờ', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x', pady=(2, 4))

        # 2-column visual thumbnail library (6 cards, cached from live video frame!)
        sample_pil = getattr(self.ui, '_last_clean_frame', None) or getattr(self.ui, '_last_frame', None)
        thumbs = BE.render_method_thumbnails(sample_pil, thumb_w=118, thumb_h=54)
        grid = tk.Frame(f, bg=p['main_panel_bg'])
        grid.pack(fill='x', pady=(0, 8))
        cur_m = c.get('method', 'gaussian')

        for idx, (m_key, m_lbl) in enumerate(BE.BLUR_METHODS):
            is_sel = (m_key == cur_m)
            cell = tk.Frame(grid, bg=p['accent_bg'] if is_sel else p['secondary_panel_bg'],
                            highlightthickness=2 if is_sel else 1,
                            highlightbackground=p['accent'] if is_sel else p['border_secondary'],
                            cursor='hand2')
            cell.grid(row=idx // 2, column=idx % 2, sticky='ew', padx=3, pady=3)
            ph = ImageTk.PhotoImage(thumbs[m_key])
            self._thumb_refs.append(ph)
            img_lbl = tk.Label(cell, image=ph, bg=cell['bg'], bd=0, cursor='hand2')
            img_lbl.pack(fill='x', padx=2, pady=(2, 1))
            txt = ('✓ ' if is_sel else '') + m_lbl
            txt_lbl = tk.Label(cell, text=txt, bg=cell['bg'],
                               fg=p['accent'] if is_sel else p['text_primary'],
                               font=('Segoe UI Semibold', -10), cursor='hand2')
            txt_lbl.pack(pady=(0, 3))
            for w_c in (cell, img_lbl, txt_lbl):
                w_c.bind('<Button-1>', lambda _e, mk=m_key: self._set_prop(c, {'mode': 'blur', 'method': mk}, redraw=True))
        grid.columnconfigure(0, weight=1)
        grid.columnconfigure(1, weight=1)

        # Core real-time sliders (§03)
        self._slider_row(f, c, 'sigma', 'Độ mờ', 0, 100, 'px', 32)
        self._feather_controls(f, c, p)
        self._slider_row(f, c, 'radius', 'Bo góc', 0, 100, 'px', 8)
        self._slider_row(f, c, 'darkness', 'Độ tối', 0, 100, '%', 10)
        self._slider_row(f, c, 'opacity', 'Độ phủ', 0, 100, '%', 100)

        # Method-specific real parameters (§04–§08)
        if cur_m == 'box':
            self._slider_row(f, c, 'box_rx', 'R ngang', 1, 60, 'px', 18)
            self._slider_row(f, c, 'box_ry', 'R dọc', 1, 60, 'px', 18)
            self._slider_row(f, c, 'box_passes', 'Số lượt', 1, 3, '×', 2)
        elif cur_m == 'directional':
            self._slider_row(f, c, 'dir_angle', 'Góc', 0, 360, '°', 0)
            self._slider_row(f, c, 'dir_dist', 'Khoảng mờ', 0, 150, 'px', 36)
        elif cur_m == 'gradient':
            r_gd = tk.Frame(f, bg=p['main_panel_bg']); r_gd.pack(fill='x', pady=3)
            tk.Label(r_gd, text='Hướng', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            gmap = dict(BE.GRADIENT_DIRS)
            rev_g = {v: k for k, v in BE.GRADIENT_DIRS}
            v_gd = tk.StringVar(value=gmap.get(c.get('grad_dir', 'bottom_up'), 'Từ dưới lên'))
            cb_gd = ttk.Combobox(r_gd, textvariable=v_gd, values=[v for _k, v in BE.GRADIENT_DIRS], state='readonly')
            cb_gd.pack(side='left', fill='x', expand=True)
            cb_gd.bind('<<ComboboxSelected>>', lambda _e: self._set_prop(c, {'grad_dir': rev_g[v_gd.get()]}))
        elif cur_m == 'smart':
            for k_f, lbl_f in [
                ('smart_auto_fit', 'Tự điều chỉnh vùng che theo dòng sub'),
                ('smart_stabilize', 'Giữ ổn định vùng che (chống rung)'),
                ('smart_only_when_sub', 'Chỉ che khi xuất hiện phụ đề'),
            ]:
                vf = tk.BooleanVar(value=bool(c.get(k_f, False)))
                tk.Checkbutton(f, text=lbl_f, variable=vf,
                               command=lambda k0=k_f, v0=vf: self._set_prop(c, {k0: v0.get()}),
                               bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                               activebackground=p['main_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')

    def _render_mosaic_controls(self, f, c, p):
        self._slider_row(f, c, 'mosaic_size', 'Cỡ ô khảm', 4, 64, 'px', 14)
        self._feather_controls(f, c, p)
        self._slider_row(f, c, 'radius', 'Bo góc', 0, 100, 'px', 8)
        self._slider_row(f, c, 'opacity', 'Độ phủ', 0, 100, '%', 100)

    def _render_solid_controls(self, f, c, p):
        r_tm = tk.Frame(f, bg=p['main_panel_bg']); r_tm.pack(fill='x', pady=(2, 6))
        tk.Label(r_tm, text='Màu phủ', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left')
        cur_tm = c.get('tint_mode', 'black')
        for tk_m, tl_m in [('black', 'Đen'), ('white', 'Trắng'), ('auto_bg', 'Tự lấy nền'), ('custom', 'Tùy chọn')]:
            on = (tk_m == cur_tm)
            def _pick_tm(m0=tk_m):
                if m0 == 'custom':
                    col = colorchooser.askcolor(c.get('tint_color', '#000000'), parent=self.ui.r)[1]
                    if col:
                        self._set_prop(c, {'tint_mode': 'custom', 'tint_color': col}, redraw=True)
                else:
                    self._set_prop(c, {'tint_mode': m0}, redraw=True)
            tk.Button(r_tm, text=tl_m, command=_pick_tm, bg=p['accent'] if on else p['card_bg'],
                      fg=p['active_button_text'] if on else p['text_primary'], bd=0, pady=3, cursor='hand2',
                      font=('Segoe UI', -9)).pack(side='left', fill='x', expand=True, padx=1)
        self._feather_controls(f, c, p)
        self._slider_row(f, c, 'radius', 'Bo góc', 0, 100, 'px', 8)
        self._slider_row(f, c, 'opacity', 'Độ phủ', 0, 100, '%', 100)

    def _render_inpaint_controls(self, f, c, p):
        tk.Label(f, text='Vá nền Telea AI tái tạo nền xung quanh vùng phụ đề (không bệt màu đen).',
                 bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10),
                 wraplength=255, justify='left', padx=8, pady=6).pack(fill='x', pady=(0, 6))
        self._feather_controls(f, c, p)
        self._slider_row(f, c, 'radius', 'Bo góc', 0, 100, 'px', 8)
        self._slider_row(f, c, 'opacity', 'Độ phủ', 0, 100, '%', 100)

    def _slider_row(self, parent, c, key, label, lo, hi, unit, default_v):
        p = self.tm.colors
        row = tk.Frame(parent, bg=p['main_panel_bg'])
        row.pack(fill='x', pady=3)
        tk.Label(row, text=label, width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        var = tk.DoubleVar(value=float(c.get(key, default_v)))
        val_lbl = tk.Label(row, text=f'{int(round(var.get()))} {unit}', width=6, bg=p['input_bg'], fg=p['text_primary'],
                           font=('Segoe UI Semibold', -10), pady=2)

        def _on_slide(v):
            iv = int(round(float(v)))
            val_lbl.configure(text=f'{iv} {unit}')
            self._live_drag(c, key, iv)

        sc = ttk.Scale(row, from_=lo, to=hi, variable=var, orient='horizontal', command=_on_slide)
        sc.pack(side='left', fill='x', expand=True, padx=(0, 6))
        sc.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, key))
        sc.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, key, int(round(var.get()))))
        val_lbl.pack(side='left')

    def _feather_controls(self, f, c, p):
        row = tk.Frame(f, bg=p['main_panel_bg'])
        row.pack(fill='x', pady=3)
        tk.Label(row, text='Mềm mép', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        linked = bool(c.get('feather_linked', True))
        var = tk.DoubleVar(value=float(c.get('feather', 12)))
        val_lbl = tk.Label(row, text=f'{int(round(var.get()))} px', width=6, bg=p['input_bg'], fg=p['text_primary'],
                           font=('Segoe UI Semibold', -10), pady=2)

        def _on_f(v):
            iv = int(round(float(v)))
            val_lbl.configure(text=f'{iv} px')
            self._live_drag(c, 'feather', iv)

        sc = ttk.Scale(row, from_=0, to=100, variable=var, orient='horizontal', command=_on_f)
        sc.pack(side='left', fill='x', expand=True, padx=(0, 4))
        sc.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, 'feather'))
        sc.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, 'feather', int(round(var.get()))))
        tk.Button(row, text='🔗' if linked else '⛓',
                  command=lambda: self._set_prop(c, {'feather_linked': not linked}, redraw=True),
                  bg=p['accent_bg'] if linked else p['card_bg'], fg=p['accent'] if linked else p['text_secondary'],
                  bd=0, padx=4, pady=1, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 3))
        val_lbl.pack(side='left')

        if not linked:
            sub = tk.Frame(f, bg=p['secondary_panel_bg'], padx=6, pady=4)
            sub.pack(fill='x', pady=(0, 4))
            for fk, fl in [('feather_top', 'Trên'), ('feather_bottom', 'Dưới'), ('feather_left', 'Trái'), ('feather_right', 'Phải')]:
                self._slider_row(sub, c, fk, fl, 0, 100, 'px', 12)

    def _coord_field(self, parent, c, key, lbl, dim_px):
        p = self.tm.colors
        tk.Label(parent, text=lbl, width=2, anchor='w', bg=p['main_panel_bg'], fg=p['text_muted'],
                 font=('Segoe UI Semibold', -10)).pack(side='left')
        raw = float(c.get(key, 0.0))
        disp = round(raw * dim_px / 100.0, 1) if self._unit_px else round(raw, 1)
        v = tk.DoubleVar(value=disp)

        def _apply(_e=None):
            val = float(v.get())
            pct = (val * 100.0 / max(1.0, dim_px)) if self._unit_px else val
            pct = max(0.0, min(100.0, round(pct, 2)))
            self._set_prop(c, {key: pct})

        sp = tk.Spinbox(parent, from_=0, to=dim_px if self._unit_px else 100, increment=1, textvariable=v,
                        width=7, bg=p['input_bg'], fg=p['text_primary'], bd=0, command=_apply,
                        font=('Segoe UI Semibold', -10))
        sp.pack(side='left', fill='x', expand=True, padx=(2, 8))
        sp.bind('<Return>', _apply)
        sp.bind('<FocusOut>', _apply)

    # ---------- ACTIONS ----------
    def _add_kf_all(self, c):
        t = int(self.ui.at)
        self.ui.mark(('c1_kf', c['id'], t))
        for prop in ('x', 'y', 'w', 'h', 'sigma', 'opacity', 'feather'):
            BE.add_keyframe(c, prop, t, float(c.get(prop, 0.0)))
        self.ui.draw()
        self.ui.status(f'Đã thêm Keyframe Blur tại {t / 1000.0:.2f}s')

    def _fit_to_subtitle(self, c):
        s2 = subtitles(self.ui.m, 'S2') or subtitles(self.ui.m, 'S1')
        if s2:
            st = s2[0].get('style', {})
            bw = float(st.get('box_w', 86.0))
            sy = float(st.get('y', 82.0))
            self._set_prop(c, {'x': round(max(0.0, 50.0 - bw / 2.0), 2), 'w': bw, 'y': round(max(0.0, sy - 6.0), 2), 'h': 12.0}, redraw=True)
            self.ui.status('Đã khớp vùng che theo vị trí phụ đề')
        else:
            self._set_prop(c, {'x': 7.0, 'y': 78.0, 'w': 86.0, 'h': 12.0}, redraw=True)

    def _apply_time_scope(self, c, scope):
        dur = max(1000, int(self.ui.m.get('dur', 10000)))
        ch = {'time_scope': scope}
        if scope in ('Toàn bộ clip', 'Toàn bộ Timeline'):
            ch.update(a=0, b=dur)
        elif scope == 'Từ Playhead đến cuối video':
            ch.update(a=int(self.ui.at), b=dur)
        elif scope == 'Theo thời gian phụ đề':
            subs = subtitles(self.ui.m, 'S1') or subtitles(self.ui.m, 'S2')
            if subs:
                ch.update(a=max(0, subs[0]['a'] - 50), b=min(dur, subs[-1]['b'] + 80))
        self._set_prop(c, ch, redraw=False)
        self.ui.draw()

    def _dup_region(self, reg):
        import studio_core as C
        self.ui.mark(('c1_dup', reg['id']))
        nc = deepcopy(reg)
        nc['id'] = C.uid()
        nc['text'] = (reg.get('text') or 'Vùng che') + ' (copy)'
        nc['y'] = max(0.0, float(reg.get('y', 78.0)) - 6.0)
        self.ui.m['clips'].append(nc)
        self.ui.choose(nc, False, False)
        self.ui.draw()
        self.ui._render_blur_live(dragging=False)
        self.render()

    def _delete_region(self, reg):
        self.ui.mark(('c1_del', reg['id']))
        self.ui.m['clips'] = [x for x in self.ui.m['clips'] if x['id'] != reg['id']]
        self.ui.draw()
        self.ui._render_blur_live(dragging=False)
        self.render()
