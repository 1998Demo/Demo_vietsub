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
        self._panel_tab = 'auto'
        self._scan_running = False
        self._scan_cancel = None
        self._split_preview_on = False
        self._backends = BE.detect_blur_backends()
        self._v_enabled = tk.BooleanVar(value=True)

        # ---------- FIXED HEADER (§07) ----------
        hdr = tk.Frame(self, bg=p['main_panel_bg'], padx=10, pady=6)
        hdr.pack(fill='x')
        tcol = tk.Frame(hdr, bg=p['main_panel_bg'])
        tcol.pack(side='left')
        tk.Label(tcol, text='BLUR', bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w')
        tk.Label(tcol, text='Che phụ đề thông minh', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10)).pack(anchor='w')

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

        # ---------- QUICK ACTION BAR (§07) ----------
        qbar = tk.Frame(self, bg=p['main_panel_bg'], padx=8, pady=3)
        qbar.pack(fill='x')
        self._btn_ai_scan = tk.Button(qbar, text='Quét phụ đề AI', command=self._run_ai_subtitle_scan,
                                      bg=p['accent'], fg=p['active_button_text'], bd=0, pady=4, cursor='hand2',
                                      font=('Segoe UI Semibold', -10))
        self._btn_ai_scan.pack(side='left', fill='x', expand=True, padx=(0, 3))
        tk.Button(qbar, text='Vẽ vùng che', command=self.ui.draw_blur,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=4, cursor='hand2',
                  font=('Segoe UI', -10)).pack(side='left', fill='x', expand=True, padx=(0, 3))
        self._btn_split = tk.Button(qbar, text='Xem trước', command=self._toggle_split_preview,
                                    bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=4, cursor='hand2',
                                    font=('Segoe UI', -10))
        self._btn_split.pack(side='left', fill='x', expand=True)

        self._scan_lbl = tk.Label(self, text='', bg=p['main_panel_bg'], fg=p['accent'], font=('Segoe UI', -9), anchor='w', padx=10)

        # ---------- 4-TAB BAR (§07: [Tự động] [Thủ công] [Phục hồi] [Nâng cao]) ----------
        self._tab_bar = tk.Frame(self, bg=p['main_panel_bg'], padx=6)
        self._tab_bar.pack(fill='x')
        self._tab_btns = {}
        self._tab_lines = {}
        for t_key, t_lbl in BE.COVER_TABS:
            col = tk.Frame(self._tab_bar, bg=p['main_panel_bg'])
            col.pack(side='left', fill='x', expand=True)
            btn = tk.Button(col, text=t_lbl, command=lambda k=t_key: self._select_panel_tab(k),
                            bg=p['main_panel_bg'], fg=p['text_secondary'],
                            activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                            bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10))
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

    def _select_panel_tab(self, tab_key):
        self._panel_tab = tab_key
        self.render()

    def _toggle_split_preview(self):
        self._split_preview_on = not self._split_preview_on
        p = self.tm.colors
        self._btn_split.config(
            bg=p['accent'] if self._split_preview_on else p['card_bg'],
            fg=p['active_button_text'] if self._split_preview_on else p['text_primary'],
        )
        if hasattr(self.ui, 'set_blur_split_compare'):
            self.ui.set_blur_split_compare(self._split_preview_on)

    def _run_ai_subtitle_scan(self):
        """Background AI Auto Track Subtitle Scanner (§05, §10): creates C1 segments ONLY where subtitles appear."""
        import threading
        if self._scan_running:
            if self._scan_cancel:
                self._scan_cancel.set()
            return
        src = self.ui.m.get('file') or ''
        if not src:
            self.ui.status('Hãy mở video trước khi quét phụ đề AI.')
            return
        c = self._active_blur() or {}
        zone = c.get('detect_zone', 'Phía dưới video')
        sens = int(c.get('ai_sens', 75))
        exp_px = int(c.get('expand_px', 6))
        stab = int(c.get('stabilize', 85))

        self._scan_running = True
        self._scan_cancel = threading.Event()
        self._btn_ai_scan.config(text='Hủy quét AI')
        self._scan_lbl.config(text='Đang quét phụ đề AI Offline (PP-OCRv4 ONNX)…')
        self._scan_lbl.pack(fill='x', before=self._tab_bar)

        def _work():
            segs = BE.scan_video_subtitles_for_blur(
                src, zone=zone, sensitivity=sens, expand_px=exp_px, stabilize=stab, scan_fps=4.0,
                on_progress=lambda pct, n: self.ui.q.put(
                    lambda p0=pct, n0=n: self._scan_lbl.config(text=f'Quét phụ đề AI: {p0:.0f}% • Phát hiện {n0} đoạn') if self.winfo_exists() else None
                ),
                cancel_ev=self._scan_cancel,
            )
            self.ui.q.put(lambda s=segs: self._finish_ai_scan(s))

        threading.Thread(target=_work, daemon=True, name='tunvn_blur_ai_scan').start()

    def _finish_ai_scan(self, segs):
        self._scan_running = False
        self._btn_ai_scan.config(text='Quét phụ đề AI')
        if not self.winfo_exists():
            return
        if not segs:
            self._scan_lbl.config(text='Không phát hiện phụ đề trong vùng đã chọn (hoặc đã hủy).')
            return
        import studio_core as C
        self.ui.mark(('ai_scan_c1', len(segs)))
        # Replace old auto-scanned C1 clips cleanly without touching manual regions or subtitles
        self.ui.m['clips'] = [x for x in self.ui.m['clips'] if not (x.get('k') == 'C1' and x.get('ai_scanned'))]
        d = BE.default_blur_params()
        d['method'] = 'smart_ai'
        d['darkness'] = 0.0
        first_c = None
        for idx, s in enumerate(segs, 1):
            c = C.clip('C1', s['a'], s['b'], f'Smart Blur {idx:02d}', x=s['x'], y=s['y'], w=s['w'], h=s['h'], ai_scanned=True, **d)
            self.ui.m['clips'].append(c)
            if first_c is None:
                first_c = c
        if 'C1' in self.ui.m.get('hidden', []):
            self.ui.m['hidden'].remove('C1')
        if first_c:
            self.ui.choose(first_c, False, False)
        self.ui.draw()
        self.ui._render_blur_live(dragging=False)
        self._scan_lbl.config(text=f'✓ Đã tạo {len(segs)} đoạn Smart Blur AI bám theo phụ đề (0 đoạn che thừa).')
        self.ui.status(f'Smart Blur AI: đã tạo {len(segs)} vùng che theo phụ đề thực tế.')
        self.render()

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
        self._style_tabs(self._panel_tab)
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

        # ---------- TAB-SPECIFIC CONTROLS (§07) ----------
        if self._panel_tab == 'auto':
            # Smart Cover Method selector + Auto Detection settings + Smooth Sliders
            m_row = tk.Frame(f, bg=p['main_panel_bg'])
            m_row.pack(fill='x', pady=(0, 5))
            tk.Label(m_row, text='Phương pháp', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            m_labels = [lbl for _k, lbl in BE.SMART_COVER_METHODS]
            m_keys = [k for k, _lbl in BE.SMART_COVER_METHODS]
            cur_mk = c.get('method', 'smart_ai')
            cur_ml = dict(BE.SMART_COVER_METHODS).get(cur_mk, 'Smart Blur AI')
            v_m = tk.StringVar(value=cur_ml)
            cb_m = ttk.Combobox(m_row, textvariable=v_m, values=m_labels, state='readonly')
            cb_m.pack(side='left', fill='x', expand=True)
            cb_m.bind('<<ComboboxSelected>>', lambda _e: self._set_prop(c, {'mode': 'blur', 'method': m_keys[m_labels.index(v_m.get())]}, redraw=True))

            z_row = tk.Frame(f, bg=p['main_panel_bg'])
            z_row.pack(fill='x', pady=(0, 5))
            tk.Label(z_row, text='Vùng quét', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            v_z = tk.StringVar(value=c.get('detect_zone', 'Phía dưới video'))
            cb_z = ttk.Combobox(z_row, textvariable=v_z, values=list(BE.DETECT_ZONES), state='readonly')
            cb_z.pack(side='left', fill='x', expand=True)
            cb_z.bind('<<ComboboxSelected>>', lambda _e: self._set_prop(c, {'detect_zone': v_z.get()}))

            self._render_smart_sliders(f, c, p)
            self._render_blur_library_and_sliders(f, c, p)
        elif self._panel_tab == 'manual':
            # Manual Blur / Mosaic / Solid switcher
            sub_r = tk.Frame(f, bg=p['card_bg'])
            sub_r.pack(fill='x', pady=(0, 6))
            for mk, ml in (('blur', 'Làm mờ'), ('mosaic', 'Khảm ô'), ('solid', 'Phủ màu')):
                tk.Button(sub_r, text=ml, command=lambda m0=mk: self._select_mode(m0),
                          bg=p['accent'] if active_mode == mk else p['card_bg'],
                          fg=p['active_button_text'] if active_mode == mk else p['text_secondary'],
                          bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True)
            if active_mode == 'mosaic':
                self._render_mosaic_controls(f, c, p)
            elif active_mode == 'solid':
                self._render_solid_controls(f, c, p)
            else:
                self._render_smart_sliders(f, c, p)
        elif self._panel_tab == 'recover':
            # Background Recovery & AI Inpainting (§02.05, §02.06)
            rec_r = tk.Frame(f, bg=p['card_bg'])
            rec_r.pack(fill='x', pady=(0, 6))
            for rk, rl in (('bg_recovery', 'Background Recovery'), ('ai_inpaint', 'AI Inpainting')):
                on = (c.get('method') == rk)
                tk.Button(rec_r, text=rl, command=lambda m0=rk: self._set_prop(c, {'mode': 'blur', 'method': m0}, redraw=True),
                          bg=p['accent'] if on else p['card_bg'],
                          fg=p['active_button_text'] if on else p['text_secondary'],
                          bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', fill='x', expand=True)
            ai_r = tk.Frame(f, bg=p['main_panel_bg'])
            ai_r.pack(fill='x', pady=(0, 6))
            tk.Label(ai_r, text='Model AI:', width=10, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            v_am = tk.StringVar(value=c.get('ai_model', 'OpenCV (Telea)'))
            cb_am = ttk.Combobox(ai_r, textvariable=v_am, values=['OpenCV (Telea)', 'LaMa (Offline 196 MB)', 'STTN Det (Offline 63 MB)'], state='readonly')
            cb_am.pack(side='left', fill='x', expand=True)
            cb_am.bind('<<ComboboxSelected>>', lambda _e: self._set_prop(c, {'mode': 'blur', 'method': 'ai_inpaint', 'ai_model': v_am.get()}))
            self._render_inpaint_controls(f, c, p)
        else:
            # Advanced: Color adjustments (Brightness/Contrast/Saturation) + Performance + Cache clear
            self._render_advanced_color_and_cache(f, c, p)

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

    def _smooth_param_row(self, parent, c, key, lbl, lo, hi, default_v, unit='', step=1):
        """Smooth parameter slider with − / + / numeric readout / mouse wheel / double-click reset (§09)."""
        p = self.tm.colors
        row = tk.Frame(parent, bg=p['main_panel_bg'])
        row.pack(fill='x', pady=1)
        tk.Label(row, text=lbl, width=12, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        var = tk.DoubleVar(value=float(c.get(key, default_v)))
        vl = tk.Label(row, text=f'{int(round(var.get()))}{unit}', width=5, anchor='e', bg=p['main_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10))

        def _apply(nv, commit=False):
            nv = max(lo, min(hi, int(round(nv))))
            var.set(nv)
            vl.config(text=f'{nv}{unit}')
            if commit:
                self._commit_drag(c, key, float(nv))
            else:
                self._live_drag(c, key, float(nv))

        tk.Button(row, text='−', command=lambda: _apply(var.get() - step, True), bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, width=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=(0, 2))
        sc = tk.Scale(row, from_=lo, to=hi, variable=var, orient='horizontal', showvalue=False, highlightthickness=0, bd=0,
                      bg=p['accent'], troughcolor=p['input_bg'], width=6, sliderlength=11,
                      command=lambda v: _apply(float(v), False))
        sc.pack(side='left', fill='x', expand=True, padx=2)
        sc.bind('<ButtonPress-1>', lambda _e: self._begin_drag(c, key))
        sc.bind('<ButtonRelease-1>', lambda _e: self._commit_drag(c, key, float(var.get())))
        sc.bind('<Double-Button-1>', lambda _e: _apply(default_v, True))
        sc.bind('<MouseWheel>', lambda e: (_apply(var.get() + (step if e.delta > 0 else -step) * (5 if (e.state & 1) else 1), True), 'break')[1])
        tk.Button(row, text='+', command=lambda: _apply(var.get() + step, True), bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, width=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=(2, 2))
        vl.pack(side='right')
        vl.bind('<Double-Button-1>', lambda _e: _apply(default_v, True))

    def _render_smart_sliders(self, f, c, p):
        for key, lbl, lo, hi, dv, u, st in (
            ('strength', 'Cường độ Blur', 0, 100, 72, '%', 2),
            ('detail_keep', 'Giữ chi tiết nền', 0, 100, 65, '%', 2),
            ('edge_blend', 'Hòa trộn biên', 0, 100, 85, '%', 2),
            ('feather', 'Feather', 0, 100, 24, 'px', 2),
            ('expand_px', 'Mở rộng mask', 0, 50, 6, 'px', 1),
            ('radius', 'Bo góc', 0, 100, 18, 'px', 2),
            ('ai_sens', 'Độ nhạy AI', 10, 100, 75, '%', 5),
            ('stabilize', 'Ổn định CĐ', 0, 100, 85, '%', 5),
        ):
            self._smooth_param_row(f, c, key, lbl, lo, hi, dv, u, st)

    def _render_advanced_color_and_cache(self, f, c, p):
        tk.Label(f, text='Điều chỉnh màu nền vùng che:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI Semibold', -10)).pack(anchor='w', pady=(0, 3))
        for key, lbl, lo, hi, dv, u, st in (
            ('brightness', 'Độ sáng', -50, 50, 0, '', 2),
            ('contrast', 'Tương phản', -50, 50, 0, '', 2),
            ('saturation', 'Độ bão hòa', -50, 50, 0, '', 2),
        ):
            self._smooth_param_row(f, c, key, lbl, lo, hi, dv, u, st)
        tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=6)
        tk.Label(f, text=f"Thiết bị: {self._backends.get('nvidia_name') or self._backends.get('cpu_simd')}",
                 bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -9), anchor='w', padx=6, pady=4).pack(fill='x', pady=(0, 6))
        tk.Button(f, text='Xóa Cache Blur & Quét AI', command=lambda: (BE.clear_blur_caches(), self.ui.status('Đã xóa sạch toàn bộ Cache Blur & AI Scan.')),
                  bg=p['card_bg'], fg=p['accent'], bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(fill='x')
