"""TunVN • Professional 'Màu sắc & LUT' Realtime Color Grading Sidebar Panel.
- Compact 290–340px Theme-synced Accordion layout (zero clutter, zero flicker)
- 3-column 16:10 Visual LUT Thumbnail Grid (36 TunVN Presets + Imported .cube + Custom Presets)
  with 150ms hover preview (no Undo mutation) & RAM Thumbnail Cache
- Realtime 60 FPS sliders: LUT Intensity, Basic (7), Light (6), White Balance, 8-band HSL, Curves, Detail (5), Film FX (4)
- Before/After Split Compare toggle + Scope selector + Copy/Paste/Save Custom Preset."""
from copy import deepcopy
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, simpledialog, ttk

import numpy as np
from PIL import Image, ImageDraw, ImageTk

import color_engine as CE


def _make_default_sample_rgb(w=96, h=60):
    """Build a rich, balanced cinematic gradient sample frame (sky + warm skin + foliage) when no video is loaded."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u = xx / max(1.0, w - 1.0)
    v = yy / max(1.0, h - 1.0)
    r = np.clip(40 + 190 * (1.0 - v) * (0.4 + 0.6 * u) + 35 * np.sin(u * 3.14), 0, 255)
    g = np.clip(55 + 140 * (1.0 - abs(v - 0.45)) + 30 * (1.0 - u), 0, 255)
    b = np.clip(75 + 160 * (1.0 - u) * (1.0 - v * 0.5), 0, 255)
    arr = np.stack([r, g, b], axis=-1).astype(np.uint8)
    # Warm foreground circle (skin-tone reference)
    cx, cy, rad = int(w * 0.58), int(h * 0.56), int(min(w, h) * 0.24)
    dist = (xx - cx) ** 2 + (yy - cy) ** 2
    m = dist <= rad * rad
    arr[m] = [215, 168, 138]
    return arr


class _ColorSliderRow(tk.Frame):
    """Compact realtime slider row with center tick, double-click reset, mousewheel & single-step commit."""

    def __init__(self, parent, label, val, vmin, vmax, default_val, tm, on_live, on_commit, fmt='{:.0f}'):
        p = tm.colors
        bg = p['main_panel_bg']
        super().__init__(parent, bg=bg)
        self._val = float(val)
        self._min = float(vmin)
        self._max = float(vmax)
        self._def = float(default_val)
        self._fmt = fmt
        self._tm = tm
        self._on_live = on_live
        self._on_commit = on_commit
        self._started = False

        tk.Label(self, text=label, width=11, anchor='w', bg=bg, fg=p['text_secondary'],
                 font=('Segoe UI', -10)).pack(side='left')
        self.cv = tk.Canvas(self, height=18, bg=bg, highlightthickness=0, bd=0, cursor='hand2')
        self.cv.pack(side='left', fill='x', expand=True, padx=(2, 4))
        self.v_lbl = tk.Label(self, text=fmt.format(self._val), width=5, anchor='e', bg=bg,
                              fg=p['text_primary'], font=('Consolas', -10))
        self.v_lbl.pack(side='left')

        self.cv.bind('<Configure>', lambda _e: self._draw())
        self.cv.bind('<Button-1>', self._press)
        self.cv.bind('<B1-Motion>', self._drag)
        self.cv.bind('<ButtonRelease-1>', self._release)
        self.cv.bind('<Double-Button-1>', self._reset)
        self.cv.bind('<MouseWheel>', self._wheel)
        self._draw()

    def set_value(self, v):
        self._val = max(self._min, min(self._max, float(v)))
        self.v_lbl.configure(text=self._fmt.format(self._val))
        self._draw()

    def _x_to_val(self, x):
        w = max(36, self.cv.winfo_width())
        pad = 7
        u = max(0.0, min(1.0, (x - pad) / float(max(1, w - 2 * pad))))
        raw = self._min + u * (self._max - self._min)
        if self._max - self._min <= 8.0:
            return round(raw, 2)
        return round(raw, 0)

    def _press(self, e):
        self._started = True
        self._val = self._x_to_val(e.x)
        self.v_lbl.configure(text=self._fmt.format(self._val))
        self._draw()
        self._on_live(self._val)

    def _drag(self, e):
        nv = self._x_to_val(e.x)
        if nv != self._val:
            self._val = nv
            self.v_lbl.configure(text=self._fmt.format(self._val))
            self._draw()
            self._on_live(self._val)

    def _release(self, _e):
        if self._started:
            self._started = False
            self._on_commit(self._val)

    def _reset(self, _e):
        self._val = self._def
        self.v_lbl.configure(text=self._fmt.format(self._val))
        self._draw()
        self._on_live(self._val)
        self._on_commit(self._val)

    def _wheel(self, e):
        step = 0.05 if (self._max - self._min <= 8.0) else (5.0 if (int(getattr(e, 'state', 0) or 0) & 0x0001) else 1.0)
        nv = max(self._min, min(self._max, round(self._val + (step if e.delta > 0 else -step), 2)))
        if nv != self._val:
            self._val = nv
            self.v_lbl.configure(text=self._fmt.format(self._val))
            self._draw()
            self._on_live(self._val)
            self._on_commit(self._val)

    def _draw(self):
        cv = self.cv
        cv.delete('all')
        p = self._tm.colors
        w = max(36, cv.winfo_width())
        h = max(16, cv.winfo_height())
        cy = h // 2
        pad = 7
        span = max(1, w - 2 * pad)
        cv.create_line(pad, cy, w - pad, cy, fill=p.get('border_secondary', '#363B41'), width=3, capstyle='round')
        # Default/zero anchor tick
        u0 = (self._def - self._min) / max(1e-5, self._max - self._min)
        x0 = pad + span * u0
        cv.create_line(x0, cy - 4, x0, cy + 4, fill=p.get('text_muted', '#666'), width=1)
        # Active segment
        u = (self._val - self._min) / max(1e-5, self._max - self._min)
        kx = pad + span * u
        acc = p.get('accent', '#59E4BB')
        if abs(kx - x0) > 1:
            cv.create_line(min(x0, kx), cy, max(x0, kx), cy, fill=acc, width=3, capstyle='round')
        cv.create_oval(kx - 5, cy - 5, kx + 5, cy + 5, fill='#F4F6F8', outline=acc, width=1.5)


class ColorGradingPanel(tk.Frame):
    """Professional 'Màu sắc & LUT' Realtime Color Grading Sidebar Panel (§02–§25)."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(parent, bg=p['main_panel_bg'], bd=0, highlightthickness=0)
        self.tm.register(self, bg='main_panel_bg')

        self._active_cat = 'Tất cả'
        self._search_var = tk.StringVar(value='')
        self._active_hsl = 'red'
        self._thumb_cache = {}   # (name, src_sig) -> PhotoImage
        self._thumb_refs = []
        self._hover_timer = None
        self._copied_grade = None
        self._split_on = False
        self._open_sections = {'lut': True, 'basic': True, 'light': False, 'hsl': False, 'curves': False, 'detail': False, 'fx': False}
        self._sliders = {}

        if not isinstance(self.ui.m.get('color_grade'), dict):
            self.ui.m['color_grade'] = CE.default_color_params()

        self._build_shell()
        self.render()
        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme_changed, owner=self)

    def _grade(self):
        if not isinstance(self.ui.m.get('color_grade'), dict):
            self.ui.m['color_grade'] = CE.default_color_params()
        return self.ui.m['color_grade']

    def _build_shell(self):
        p = self.tm.colors
        # Fixed Header
        hdr = tk.Frame(self, bg=p['main_panel_bg'], padx=10, pady=8)
        hdr.pack(fill='x')
        self._hdr = hdr
        tk.Label(hdr, text='Màu sắc & LUT', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        self._v_en = tk.BooleanVar(value=bool(self._grade().get('enabled', True)))
        tk.Checkbutton(
            hdr, text='Bật', variable=self._v_en, command=self._toggle_enabled,
            bg=p['main_panel_bg'], fg=p['accent'], selectcolor=p['input_bg'],
            activebackground=p['main_panel_bg'], font=('Segoe UI Semibold', -10),
        ).pack(side='right')

        # Top Action Buttons (§03)
        bar = tk.Frame(self, bg=p['main_panel_bg'], padx=10)
        bar.pack(fill='x', pady=(0, 6))
        self._bar = bar
        for txt, cmd, acc in [
            ('+ Nhập LUT', self._import_luts, True),
            ('Lưu mẫu', self._save_preset, False),
            ('So sánh', self._toggle_split, False),
            ('Đặt lại', self.reset_all, False),
        ]:
            tk.Button(
                bar, text=txt, command=cmd,
                bg=p['accent'] if acc else p['card_bg'],
                fg=p['active_button_text'] if acc else p['text_primary'],
                bd=0, padx=7, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', padx=(0, 4))

        # Search input
        sr = tk.Frame(self, bg=p['main_panel_bg'], padx=10)
        sr.pack(fill='x', pady=(0, 5))
        self._sr = sr
        ent = tk.Entry(sr, textvariable=self._search_var, bg=p['input_bg'], fg=p['text_primary'],
                       insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -10))
        ent.pack(fill='x', ipady=4)
        self._search_var.trace_add('write', lambda *_: self._render_lut_grid())

        # Scrollable Accordion Body
        wrap = tk.Frame(self, bg=p['main_panel_bg'])
        wrap.pack(fill='both', expand=True)
        cv = tk.Canvas(wrap, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        self._cv = cv
        self.inner = tk.Frame(cv, bg=p['main_panel_bg'], padx=10, pady=4)
        self._wid = cv.create_window((0, 0), window=self.inner, anchor='nw')
        self.inner.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(self._wid, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

    def _toggle_enabled(self):
        self.ui.mark(('color_en',))
        self._grade()['enabled'] = bool(self._v_en.get())
        self.ui._render_color_live(dragging=False)

    def _toggle_split(self):
        self._split_on = not self._split_on
        self.ui._color_split_compare = self._split_on
        self.ui._render_color_live(dragging=False)
        self.ui.status('Chế độ so sánh Trái (Gốc) / Phải (Đã chỉnh): ' + ('BẬT' if self._split_on else 'TẮT'))

    def _import_luts(self):
        paths = fd.askopenfilenames(parent=self.ui.r, title='Nhập LUT .cube', filetypes=[('3D/1D LUT (.cube)', '*.cube')])
        if not paths:
            return
        imp, errs = CE.import_cube_files(paths)
        if imp:
            self._active_cat = 'Đã nhập'
            self.ui.status(f'Đã nhập {len(imp)} LUT: {", ".join(imp[:3])}')
            self.render()
        if errs:
            mb.showwarning('LUT không hợp lệ', '\n'.join(errs[:5]), parent=self.ui.r)

    def _save_preset(self):
        nm = simpledialog.askstring('Lưu Preset màu cá nhân', 'Tên Preset:', parent=self.ui.r)
        if nm and nm.strip():
            CE.save_user_color_preset(nm.strip(), self._grade())
            self.ui.status(f'Đã lưu Preset màu: {nm.strip()}')
            self.render()

    def reset_all(self, mark_undo=True):
        if mark_undo:
            self.ui.mark(('color_reset',))
        self.ui.m['color_grade'] = CE.default_color_params()
        self._v_en.set(True)
        self._split_on = False
        self.ui._color_split_compare = False
        self.ui._render_color_live(dragging=False)
        self.render()

    def reset_for_new_session(self):
        self._thumb_cache.clear()
        self.ui.m['color_grade'] = CE.default_color_params()
        self._v_en.set(True)
        self._split_on = False
        self.ui._color_split_compare = False
        if self.winfo_exists():
            self.render()

    def _set_val_live(self, key, val):
        self._grade()[key] = val
        self.ui._render_color_live(dragging=True)

    def _set_val_commit(self, key, val):
        self.ui.mark(('color_sl', key))
        self._grade()[key] = val
        self.ui._render_color_live(dragging=False)

    def _sample_base_rgb(self):
        disp = getattr(self.ui, '_cached_disp_rgb', None)
        if disp is not None and disp.size > 0:
            im = Image.fromarray(disp).resize((88, 54), Image.BILINEAR)
            return np.asarray(im), (self.ui.m.get('file', ''), disp.shape)
        return _make_default_sample_rgb(88, 54), ('default', (54, 88))

    def _get_thumb(self, name, grade_spec, base_rgb, src_sig):
        key = (name, src_sig)
        if key in self._thumb_cache:
            return self._thumb_cache[key]
        out = CE.apply_color_grade_to_rgb(base_rgb, grade_spec, t_ms=0, dragging=True)
        ph = ImageTk.PhotoImage(Image.fromarray(out), master=self.ui.r)
        self._thumb_cache[key] = ph
        return ph

    def _apply_preset_item(self, item):
        self.ui.mark(('color_preset', item['name']))
        g = self._grade()
        g['enabled'] = True
        self._v_en.set(True)
        if item.get('path'):
            g['lut_path'] = item['path']
            g['preset'] = item['name']
            g['lut_intensity'] = 70.0
        elif item.get('custom_grade'):
            g.update(deepcopy(item['custom_grade']))
            g['preset'] = item['name']
        else:
            g['lut_path'] = ''
            g['preset'] = item['name']
            if item['name'] != 'Gốc – Không LUT' and float(g.get('lut_intensity', 0)) < 5.0:
                g['lut_intensity'] = 70.0
        self.ui._render_color_live(dragging=False)
        self._render_lut_grid()
        if 'lut_intensity' in self._sliders:
            self._sliders['lut_intensity'].set_value(g['lut_intensity'])

    def _hover_enter(self, item):
        if self._hover_timer:
            try:
                self.after_cancel(self._hover_timer)
            except Exception:
                pass
        def _show():
            tmp = deepcopy(self._grade())
            tmp['enabled'] = True
            if item.get('path'):
                tmp['lut_path'] = item['path']
                tmp['lut_intensity'] = 70.0
            else:
                tmp['lut_path'] = ''
                tmp['preset'] = item['name']
                tmp['lut_intensity'] = 70.0
            self.ui._render_color_live(dragging=True, override_grade=tmp)
        self._hover_timer = self.after(150, _show)

    def _hover_leave(self):
        if self._hover_timer:
            try:
                self.after_cancel(self._hover_timer)
            except Exception:
                pass
            self._hover_timer = None
        self.ui._render_color_live(dragging=False)

    def _render_lut_grid(self):
        if not hasattr(self, '_grid_box') or not self._grid_box.winfo_exists():
            return
        for w in self._grid_box.winfo_children():
            w.destroy()
        self._thumb_refs = []
        p = self.tm.colors
        q = self._search_var.get().strip().lower()
        cat = self._active_cat

        items = list(CE.TUNVN_COLOR_PRESETS)
        for imp in CE.list_imported_luts():
            items.append(imp)
        for nm, cg in CE.load_user_color_presets().items():
            items.append({'name': nm, 'cat': 'Cá nhân', 'desc': 'Preset cá nhân TunVN', 'custom_grade': cg})

        shown = []
        for it in items:
            if it['name'] == 'Gốc – Không LUT':
                if not q:
                    shown.append(it)
                continue
            if cat != 'Tất cả' and it.get('cat') != cat:
                continue
            if q and q not in it['name'].lower() and q not in (it.get('desc') or '').lower():
                continue
            shown.append(it)

        base_rgb, src_sig = self._sample_base_rgb()
        cur_name = self._grade().get('preset', 'Gốc – Không LUT')
        for idx, it in enumerate(shown[:39]):
            spec = CE.default_color_params()
            spec['lut_intensity'] = 80.0
            if it.get('path'):
                spec['lut_path'] = it['path']
            elif it.get('custom_grade'):
                spec.update(it['custom_grade'])
            else:
                spec['preset'] = it['name']
            ph = self._get_thumb(it['name'], spec, base_rgb, src_sig)
            self._thumb_refs.append(ph)

            is_sel = (it['name'] == cur_name)
            card = tk.Frame(
                self._grid_box, bg=p['secondary_panel_bg'],
                highlightthickness=2 if is_sel else 1,
                highlightbackground=p['accent'] if is_sel else p['border_secondary'],
                cursor='hand2',
            )
            card.grid(row=idx // 3, column=idx % 3, padx=3, pady=3, sticky='nsew')
            lbl_i = tk.Label(card, image=ph, bg=p['secondary_panel_bg'], bd=0)
            lbl_i.pack(fill='x')
            short_nm = it['name'][:13]
            lbl_t = tk.Label(card, text=('✓ ' if is_sel else '') + short_nm, bg=p['secondary_panel_bg'],
                             fg=p['accent'] if is_sel else p['text_secondary'], font=('Segoe UI', -9))
            lbl_t.pack(fill='x', pady=(1, 2))

            for el in (card, lbl_i, lbl_t):
                el.bind('<Button-1>', lambda _e, x=it: self._apply_preset_item(x))
                el.bind('<Enter>', lambda _e, x=it: self._hover_enter(x))
                el.bind('<Leave>', lambda _e: self._hover_leave())

    def _accordion(self, parent, sec_key, title):
        p = self.tm.colors
        is_open = bool(self._open_sections.get(sec_key, False))
        hdr = tk.Button(
            parent, text=('▾  ' if is_open else '▸  ') + title, anchor='w',
            command=lambda k=sec_key: (self._open_sections.__setitem__(k, not self._open_sections.get(k, False)), self.render()),
            bg=p['secondary_panel_bg'], fg=p['text_primary'], bd=0, padx=8, pady=5,
            cursor='hand2', font=('Segoe UI Semibold', -11),
        )
        hdr.pack(fill='x', pady=(6, 2))
        if not is_open:
            return None
        box = tk.Frame(parent, bg=p['main_panel_bg'], padx=2, pady=4)
        box.pack(fill='x')
        return box

    def render(self):
        for w in self.inner.winfo_children():
            w.destroy()
        self._sliders.clear()
        p = self.tm.colors
        g = self._grade()

        # 1. Thư viện LUT
        sec_lut = self._accordion(self.inner, 'lut', 'Thư viện LUT (36 Preset + .cube)')
        if sec_lut is not None:
            cat_bar = tk.Frame(sec_lut, bg=p['main_panel_bg'])
            cat_bar.pack(fill='x', pady=(0, 4))
            for idx, c_nm in enumerate(CE.COLOR_CATEGORIES):
                on = (c_nm == self._active_cat)
                tk.Button(
                    cat_bar, text=c_nm, command=lambda x=c_nm: (setattr(self, '_active_cat', x), self.render()),
                    bg=p['accent'] if on else p['card_bg'],
                    fg=p['active_button_text'] if on else p['text_secondary'],
                    bd=0, padx=5, pady=2, cursor='hand2', font=('Segoe UI', -9),
                ).grid(row=idx // 4, column=idx % 4, padx=2, pady=2, sticky='ew')
            self._grid_box = tk.Frame(sec_lut, bg=p['main_panel_bg'])
            self._grid_box.pack(fill='x', pady=(2, 4))
            self._render_lut_grid()

            # LUT Intensity slider (§07)
            sl_i = _ColorSliderRow(
                sec_lut, 'Cường độ LUT', g.get('lut_intensity', 70.0), 0, 100, 70.0, self.tm,
                lambda v: self._set_val_live('lut_intensity', v),
                lambda v: self._set_val_commit('lut_intensity', v),
                fmt='{:.0f}%',
            )
            sl_i.pack(fill='x', pady=2)
            self._sliders['lut_intensity'] = sl_i

        # 2. Điều chỉnh cơ bản (§08)
        sec_b = self._accordion(self.inner, 'basic', 'Điều chỉnh cơ bản')
        if sec_b is not None:
            for lbl, k, vmin, vmax, df, fmt in [
                ('Phơi sáng', 'exposure', -3.0, 3.0, 0.0, '{:+.2f}'),
                ('Độ sáng', 'brightness', -100, 100, 0, '{:+.0f}'),
                ('Tương phản', 'contrast', -100, 100, 0, '{:+.0f}'),
                ('Bão hòa', 'saturation', -100, 100, 0, '{:+.0f}'),
                ('Rực màu', 'vibrance', -100, 100, 0, '{:+.0f}'),
                ('Nhiệt độ màu', 'temperature', -100, 100, 0, '{:+.0f}'),
                ('Sắc thái', 'tint', -100, 100, 0, '{:+.0f}'),
            ]:
                sl = _ColorSliderRow(sec_b, lbl, g.get(k, df), vmin, vmax, df, self.tm,
                                     lambda v, k0=k: self._set_val_live(k0, v),
                                     lambda v, k0=k: self._set_val_commit(k0, v), fmt=fmt)
                sl.pack(fill='x', pady=1)
                self._sliders[k] = sl

        # 3. Ánh sáng (§09)
        sec_l = self._accordion(self.inner, 'light', 'Ánh sáng')
        if sec_l is not None:
            for lbl, k, vmin, vmax, df, fmt in [
                ('Highlights', 'highlights', -100, 100, 0, '{:+.0f}'),
                ('Shadows', 'shadows', -100, 100, 0, '{:+.0f}'),
                ('Whites', 'whites', -100, 100, 0, '{:+.0f}'),
                ('Blacks', 'blacks', -100, 100, 0, '{:+.0f}'),
                ('Gamma', 'gamma', 0.5, 2.0, 1.0, '{:.2f}'),
                ('Fade', 'fade', 0, 100, 0, '{:.0f}'),
            ]:
                sl = _ColorSliderRow(sec_l, lbl, g.get(k, df), vmin, vmax, df, self.tm,
                                     lambda v, k0=k: self._set_val_live(k0, v),
                                     lambda v, k0=k: self._set_val_commit(k0, v), fmt=fmt)
                sl.pack(fill='x', pady=1)

        # 4. HSL 8 màu (§11)
        sec_h = self._accordion(self.inner, 'hsl', 'Chỉnh màu HSL (8 dải màu)')
        if sec_h is not None:
            dots = tk.Frame(sec_h, bg=p['main_panel_bg'])
            dots.pack(fill='x', pady=(0, 6))
            for hk, _hnm, hcol, _hdeg in CE.HSL_BANDS:
                on = (hk == self._active_hsl)
                tk.Button(
                    dots, text='●', command=lambda x=hk: (setattr(self, '_active_hsl', x), self.render()),
                    bg=p['accent_bg'] if on else p['main_panel_bg'], fg=hcol, bd=0,
                    padx=5, pady=1, cursor='hand2', font=('Segoe UI', -14),
                ).pack(side='left', expand=True)
            cur_hsl = list((g.get('hsl') or {}).get(self._active_hsl, [0.0, 0.0, 0.0]))
            for idx_h, lbl in enumerate(('Hue', 'Saturation', 'Lightness')):
                def _hlive(v, ih=idx_h, bk=self._active_hsl):
                    g.setdefault('hsl', {})[bk] = list(g.get('hsl', {}).get(bk, [0.0, 0.0, 0.0]))
                    g['hsl'][bk][ih] = float(v)
                    self.ui._render_color_live(dragging=True)
                def _hcom(v, ih=idx_h, bk=self._active_hsl):
                    self.ui.mark(('color_hsl', bk, ih))
                    _hlive(v, ih, bk)
                    self.ui._render_color_live(dragging=False)
                _ColorSliderRow(sec_h, lbl, cur_hsl[idx_h], -100, 100, 0, self.tm, _hlive, _hcom, fmt='{:+.0f}').pack(fill='x', pady=1)

        # 5. Đường cong màu (§12)
        sec_c = self._accordion(self.inner, 'curves', 'Đường cong màu (Curves)')
        if sec_c is not None:
            v_cv = tk.StringVar(value=g.get('curve', 'Linear'))
            cb_cv = ttk.Combobox(sec_c, textvariable=v_cv, values=list(CE.CURVE_PRESETS), state='readonly')
            cb_cv.pack(fill='x', pady=2)
            cb_cv.bind('<<ComboboxSelected>>', lambda _e: self._set_val_commit('curve', v_cv.get()))

        # 6. Chi tiết hình ảnh (§14)
        sec_d = self._accordion(self.inner, 'detail', 'Chi tiết hình ảnh')
        if sec_d is not None:
            for lbl, k, vmin, vmax in [
                ('Sắc nét', 'sharpen', 0, 100),
                ('Độ rõ', 'clarity', -100, 100),
                ('Giảm nhiễu', 'denoise', 0, 100),
                ('Giảm sương', 'dehaze', 0, 100),
                ('Độ mềm', 'softness', 0, 100),
            ]:
                _ColorSliderRow(sec_d, lbl, g.get(k, 0), vmin, vmax, 0, self.tm,
                                lambda v, k0=k: self._set_val_live(k0, v),
                                lambda v, k0=k: self._set_val_commit(k0, v), fmt='{:.0f}').pack(fill='x', pady=1)

        # 7. Hiệu ứng điện ảnh (§15)
        sec_f = self._accordion(self.inner, 'fx', 'Hiệu ứng điện ảnh')
        if sec_f is not None:
            for lbl, k in [('Tối viền', 'vignette'), ('Hạt phim', 'grain'), ('Ánh sáng mềm', 'glow'), ('Lệch màu', 'chromatic')]:
                _ColorSliderRow(sec_f, lbl, g.get(k, 0), 0, 100, 0, self.tm,
                                lambda v, k0=k: self._set_val_live(k0, v),
                                lambda v, k0=k: self._set_val_commit(k0, v), fmt='{:.0f}').pack(fill='x', pady=1)

        # 8. Phạm vi & Sao chép màu (§17)
        r_sc = tk.Frame(self.inner, bg=p['main_panel_bg'])
        r_sc.pack(fill='x', pady=(8, 4))
        tk.Label(r_sc, text='Áp dụng:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        v_sc = tk.StringVar(value=g.get('scope', CE.APPLY_SCOPES[0]))
        cb_sc = ttk.Combobox(r_sc, textvariable=v_sc, values=list(CE.APPLY_SCOPES), state='readonly')
        cb_sc.pack(side='left', fill='x', expand=True, padx=(6, 0))
        cb_sc.bind('<<ComboboxSelected>>', lambda _e: self._set_val_commit('scope', v_sc.get()))

        r_cp = tk.Frame(self.inner, bg=p['main_panel_bg'])
        r_cp.pack(fill='x', pady=(2, 8))
        tk.Button(r_cp, text='Sao chép màu', command=lambda: (setattr(self, '_copied_grade', deepcopy(self._grade())), self.ui.status('Đã sao chép cấu hình màu')),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=4, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', expand=True, fill='x', padx=(0, 3))
        tk.Button(r_cp, text='Dán màu', command=self._paste_grade,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=4, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', expand=True, fill='x', padx=(3, 0))

    def _paste_grade(self):
        if not self._copied_grade:
            return
        self.ui.mark(('color_paste',))
        self.ui.m['color_grade'] = deepcopy(self._copied_grade)
        self.ui._render_color_live(dragging=False)
        self.render()
        self.ui.status('Đã dán cấu hình màu')

    def _on_theme_changed(self, _tm=None):
        if not self.winfo_exists():
            return
        p = self.tm.colors
        for w in (self, self._hdr, self._bar, self._sr, self._cv, self.inner):
            w.configure(bg=p['main_panel_bg'])
        self.render()
