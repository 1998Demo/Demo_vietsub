"""DM Tun VN • Professional 2-Column Manual STT Studio (1080x700).
- Header: DM | Bóc phụ đề thủ công (STT) + live green status pill + X
- Left Column (38%): Nguồn & cấu hình (Source + Browse, Scope badges, Language & Device, Engine, Model, Target Track, Clean & Protect checkboxes)
- Right Column (62%): Nghe & kiểm tra (Real Waveform Canvas + Transport, Live Editable Phụ đề gốc list, Green Completion Card, Collapsible Log)
- Fixed Footer: [Tự động đóng khi hoàn thành] [Lưu cấu hình] | Idle / Running / Done ([Đóng] [Bóc lại toàn bộ] [Dịch toàn bộ N dòng])
- 100% Live ThemeManager sync + Escape close + Playhead preservation."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk

import studio_core as C
from studio_core import E


def _fmt_tc(ms):
    ms = max(0, int(ms or 0))
    m = (ms // 60000) % 60
    s = (ms // 1000) % 60
    rem = ms % 1000
    return f'{m:02d}:{s:02d}.{rem:03d}'


class ManualSTTDialog(tk.Toplevel):
    """2-Column Theme-Synced Manual STT Studio matching DM Tun VN reference design."""

    def __init__(self, ui, target_clip=None):
        import stt_studio as SS
        self._SS = SS
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['app_bg'])
        self.title('TV | Bóc phụ đề thủ công (STT)')
        self.transient(ui.r)
        if hasattr(ui, 'brand'):
            ui.brand.apply_window_icon(self)
        self._theme_manager = self.tm
        self.tm.register(self, bg='app_bg')
        self.tm.track_window(self)

        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(1080, max(880, sw - 50)), min(700, max(580, sh - 70))
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(880, 580)

        self.target_clip = target_clip
        self.prefs = SS.load_stt_prefs()
        self.external_file = ''
        self.runner = None
        self.state = 'idle'
        self.last_report = None
        self.last_error = ''
        self._models_list = []
        self._log_open = False
        self._sel_cue_id = None

        self._init_vars()
        self._build_ui()
        self._refresh_source_info()
        self._refresh_models()
        self._refresh_sub_list()
        self._draw_waveform()
        self._set_state('idle')

        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme_changed, owner=self)
        self.protocol('WM_DELETE_WINDOW', self._on_close_btn)
        self.bind('<Escape>', lambda _e: self._on_close_btn())

    def _init_vars(self):
        SS = self._SS
        pr = self.prefs
        default_scope = 'Clip đang chọn' if self.target_clip is not None else 'Toàn bộ video'
        self.v_source_kind = tk.StringVar(value='Clip đang chọn trên Timeline' if self.target_clip else 'Video đang mở (V1)')
        self.v_scope = tk.StringVar(value=default_scope)
        self.v_custom_from = tk.StringVar(value='00:00')
        self.v_custom_to = tk.StringVar(value=E.stamp(self.ui.m.get('dur', 0))[3:8])
        self.v_lang = tk.StringVar(value=pr.get('language', SS.LANGUAGES[0][0]))
        self.v_engine = tk.StringVar(value=pr.get('engine', SS.ENGINES[0]))
        self.v_model = tk.StringVar(value='')
        self.v_device = tk.StringVar(value='CUDA (GPU)' if getattr(self.ui.hw_accel, 'has_nvidia', False) else 'CPU')
        self.v_track = tk.StringVar(value=pr.get('target_track', 'S1'))
        self.v_conflict = tk.StringVar(value=pr.get('conflict_mode', SS.CONFLICT_MODES[0]))
        self.v_clean = tk.BooleanVar(value=bool(pr.get('clean_stt', True)))
        self.v_protect_manual = tk.BooleanVar(value=bool(pr.get('protect_manual', True)))
        self.v_save_def = tk.BooleanVar(value=bool(pr.get('save_default', False)))
        self.v_auto_close = tk.BooleanVar(value=bool(pr.get('auto_close', False)))
        self.v_edit_cue = tk.StringVar(value='')

    def _build_ui(self):
        p = self.tm.colors
        SS = self._SS

        # ---------- HEADER ----------
        hdr = tk.Frame(self, bg=p['title_bar_bg'], padx=16, pady=10)
        hdr.pack(fill='x')
        self._hdr = hdr
        if hasattr(self.ui, 'brand'):
            self.ui.brand.make_dialog_logo_label(hdr, p['title_bar_bg'], size=24).pack(side='left')
        else:
            tk.Label(hdr, text='TV', bg='#FF1717', fg='#FFFFFF', font=('Segoe UI Bold', -13), padx=8, pady=2).pack(side='left')
        tk.Label(hdr, text='  |  Bóc phụ đề thủ công (STT)', bg=p['title_bar_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -15)).pack(side='left')
        tk.Button(hdr, text='✕', command=self._on_close_btn, bg=p['title_bar_bg'], fg=p['text_secondary'],
                  activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                  bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -13)).pack(side='right')
        self.state_badge = tk.Label(hdr, text='● Sẵn sàng', bg=p['accent_bg'], fg=p['status_ok'],
                                    font=('Segoe UI Semibold', -11), padx=10, pady=3)
        self.state_badge.pack(side='right', padx=(0, 8))

        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # ---------- FIXED FOOTER (GUARANTEED VISIBLE) ----------
        self.footer = tk.Frame(self, bg=p['title_bar_bg'], padx=16, height=58)
        self.footer.pack(side='bottom', fill='x')
        self.footer.pack_propagate(False)
        self.footer.columnconfigure(0, weight=1)
        self.footer.columnconfigure(1, weight=0)
        self.footer.rowconfigure(0, weight=1)
        tk.Frame(self, bg=p['divider'], height=1).pack(side='bottom', fill='x')

        chk_wrap = tk.Frame(self.footer, bg=p['title_bar_bg'])
        chk_wrap.grid(row=0, column=0, sticky='w')
        self._chk_wrap = chk_wrap
        tk.Checkbutton(
            chk_wrap, text='Tự động đóng khi hoàn thành', variable=self.v_auto_close,
            bg=p['title_bar_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
            activebackground=p['title_bar_bg'], font=('Segoe UI', -10),
        ).pack(side='left', padx=(0, 14))
        tk.Checkbutton(
            chk_wrap, text='Lưu cấu hình mặc định', variable=self.v_save_def,
            bg=p['title_bar_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
            activebackground=p['title_bar_bg'], font=('Segoe UI', -10),
        ).pack(side='left')
        self.btn_bar = tk.Frame(self.footer, bg=p['title_bar_bg'])
        self.btn_bar.grid(row=0, column=1, sticky='e')

        # ---------- 2-COLUMN BODY (38% LEFT / 62% RIGHT) ----------
        body = tk.Frame(self, bg=p['app_bg'], padx=14, pady=12)
        body.pack(fill='both', expand=True)
        self._body = body
        body.columnconfigure(0, weight=38, uniform='stt_cols')
        body.columnconfigure(1, weight=62, uniform='stt_cols')
        body.rowconfigure(0, weight=1)

        # ===== LEFT COLUMN: NGUỒN & CẤU HÌNH =====
        left = tk.Frame(body, bg=p['main_panel_bg'], padx=14, pady=12,
                        highlightthickness=1, highlightbackground=p['border_secondary'])
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        self._left = left

        tk.Label(left, text='⚙  Nguồn & cấu hình', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14), anchor='w').pack(fill='x', pady=(0, 10))

        # Nguồn âm thanh + Browse
        tk.Label(left, text='Nguồn âm thanh', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11), anchor='w').pack(fill='x')
        r_src = tk.Frame(left, bg=p['main_panel_bg']); r_src.pack(fill='x', pady=(3, 2))
        cb_sk = ttk.Combobox(r_src, textvariable=self.v_source_kind, state='readonly',
                             values=['Video đang mở (V1)', 'Clip đang chọn trên Timeline', 'Tệp ngoài...'])
        cb_sk.pack(side='left', fill='x', expand=True, padx=(0, 4))
        cb_sk.bind('<<ComboboxSelected>>', lambda _e: self._on_source_kind_change())
        tk.Button(r_src, text='📁', command=self._pick_external_file, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=8, pady=3, cursor='hand2').pack(side='left')
        self.meta_lbl = tk.Label(left, text='', bg=p['main_panel_bg'], fg=p['text_muted'],
                                 font=('Segoe UI', -9), anchor='w')
        self.meta_lbl.pack(fill='x', pady=(0, 8))

        # Scope badges
        sc_card = tk.Frame(left, bg=p['accent_bg'], padx=10, pady=6,
                           highlightthickness=1, highlightbackground=p['accent'])
        sc_card.pack(fill='x', pady=(0, 5))
        self._sc_card = sc_card
        tk.Label(sc_card, text='✓  Phạm vi bóc', bg=p['accent_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -10)).pack(side='left')
        cb_sc = ttk.Combobox(sc_card, textvariable=self.v_scope, state='readonly', width=15,
                             values=['Toàn bộ video', 'Clip đang chọn', 'Vùng In/Out'])
        cb_sc.pack(side='right')
        cb_sc.bind('<<ComboboxSelected>>', lambda _e: self._refresh_source_info())

        self.range_lbl = tk.Label(left, text='', bg=p['main_panel_bg'], fg=p['accent'],
                                  font=('Consolas', -10), anchor='w')
        self.range_lbl.pack(fill='x', pady=(0, 8))

        # Ngôn ngữ nói + Thiết bị
        r_ld = tk.Frame(left, bg=p['main_panel_bg']); r_ld.pack(fill='x', pady=(0, 8))
        c_l = tk.Frame(r_ld, bg=p['main_panel_bg']); c_l.pack(side='left', fill='x', expand=True, padx=(0, 4))
        tk.Label(c_l, text='Ngôn ngữ nói', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w').pack(fill='x')
        ttk.Combobox(c_l, textvariable=self.v_lang, state='readonly', values=[x[0] for x in SS.LANGUAGES]).pack(fill='x', pady=(2, 0))

        c_d = tk.Frame(r_ld, bg=p['main_panel_bg']); c_d.pack(side='left', fill='x', expand=True, padx=(4, 0))
        tk.Label(c_d, text='Thiết bị', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w').pack(fill='x')
        ttk.Combobox(c_d, textvariable=self.v_device, state='readonly', values=['CUDA (GPU)', 'CPU']).pack(fill='x', pady=(2, 0))

        # Phương thức STT
        tk.Label(left, text='Phương thức STT', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10), anchor='w').pack(fill='x')
        cb_eng = ttk.Combobox(left, textvariable=self.v_engine, state='readonly', values=list(SS.ENGINES))
        cb_eng.pack(fill='x', pady=(2, 8))
        cb_eng.bind('<<ComboboxSelected>>', lambda _e: self._refresh_models())

        # Model STT
        tk.Label(left, text='Model STT', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10), anchor='w').pack(fill='x')
        self.cb_mod = ttk.Combobox(left, textvariable=self.v_model, state='readonly')
        self.cb_mod.pack(fill='x', pady=(2, 8))

        # Ghi vào track + conflict mode
        tk.Label(left, text='Ghi vào track', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10), anchor='w').pack(fill='x')
        r_tk = tk.Frame(left, bg=p['main_panel_bg']); r_tk.pack(fill='x', pady=(2, 8))
        cb_tk = ttk.Combobox(r_tk, textvariable=self.v_track, state='readonly', width=7, values=['S1', 'S2'])
        cb_tk.pack(side='left', padx=(0, 5))
        cb_tk.bind('<<ComboboxSelected>>', lambda _e: self._refresh_sub_list())
        ttk.Combobox(r_tk, textvariable=self.v_conflict, state='readonly', values=list(SS.CONFLICT_MODES)).pack(side='left', fill='x', expand=True)

        # Clean & Protect checkboxes
        tk.Checkbutton(left, text='Lọc nhiễu (Clean STT)', variable=self.v_clean,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['main_panel_bg'], font=('Segoe UI', -10), anchor='w').pack(fill='x', pady=1)
        tk.Checkbutton(left, text='Giữ câu đã sửa thủ công', variable=self.v_protect_manual,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['main_panel_bg'], font=('Segoe UI', -10), anchor='w').pack(fill='x', pady=1)

        # ===== RIGHT COLUMN: NGHE & KIỂM TRA + PHỤ ĐỀ GỐC + HOÀN TẤT =====
        right = tk.Frame(body, bg=p['secondary_panel_bg'], padx=14, pady=12,
                         highlightthickness=1, highlightbackground=p['border_secondary'])
        right.grid(row=0, column=1, sticky='nsew')
        self._right = right

        r_rh = tk.Frame(right, bg=p['secondary_panel_bg']); r_rh.pack(fill='x', pady=(0, 6))
        tk.Label(r_rh, text='🔊  Nghe & kiểm tra', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        tk.Button(r_rh, text='▶  Bóc thử', command=self.start_stt, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                  padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

        # Waveform Canvas
        self.wave_cv = tk.Canvas(right, height=64, bg=p['app_bg'], highlightthickness=1, highlightbackground=p['border_secondary'])
        self.wave_cv.pack(fill='x', pady=(0, 6))
        self.wave_cv.bind('<Configure>', lambda _e: self._draw_waveform())

        # Mini Transport
        r_tr = tk.Frame(right, bg=p['secondary_panel_bg']); r_tr.pack(fill='x', pady=(0, 8))
        self.btn_play = tk.Button(r_tr, text='▶', command=self._toggle_play, bg=p['accent'], fg=p['active_button_text'],
                                  bd=0, width=3, pady=2, cursor='hand2', font=('Segoe UI Bold', -11))
        self.btn_play.pack(side='left', padx=(0, 6))
        self.tc_lbl = tk.Label(r_tr, text=f'00:00.000 / {_fmt_tc(self.ui.m.get("dur", 0))}',
                               bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Consolas', -11))
        self.tc_lbl.pack(side='left')
        self.stats_lbl = tk.Label(r_tr, text='Thời gian: 0.0s • 0 câu', bg=p['secondary_panel_bg'],
                                  fg=p['text_muted'], font=('Segoe UI', -10))
        self.stats_lbl.pack(side='right')

        # Phụ đề gốc live list
        r_sh = tk.Frame(right, bg=p['secondary_panel_bg']); r_sh.pack(fill='x', pady=(0, 4))
        tk.Label(r_sh, text='Phụ đề gốc', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')
        self.cnt_badge = tk.Label(r_sh, text='0 dòng', bg=p['card_bg'], fg=p['accent'],
                                  font=('Segoe UI Semibold', -10), padx=8, pady=1)
        self.cnt_badge.pack(side='left', padx=(8, 0))

        self._apply_tv_style()
        tv_f = tk.Frame(right, bg=p['secondary_panel_bg'])
        tv_f.pack(fill='both', expand=True, pady=(0, 4))
        self.tv = ttk.Treeview(tv_f, columns=('tc', 'txt'), show='headings', selectmode='browse', style='DMStt.Treeview', height=6)
        self.tv.heading('tc', text='Thời gian')
        self.tv.heading('txt', text='Nội dung nhận diện')
        self.tv.column('tc', width=92, minwidth=80, stretch=False, anchor='center')
        self.tv.column('txt', width=400, minwidth=180, stretch=True)
        sb_tv = ttk.Scrollbar(tv_f, orient='vertical', command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb_tv.set)
        sb_tv.pack(side='right', fill='y')
        self.tv.pack(side='left', fill='both', expand=True)
        self.tv.bind('<<TreeviewSelect>>', self._on_sel_cue)

        # Single-click direct edit bar for active cue
        r_ed = tk.Frame(right, bg=p['main_panel_bg'], padx=6, pady=4)
        r_ed.pack(fill='x', pady=(0, 6))
        self._r_ed = r_ed
        tk.Label(r_ed, text='Sửa nhanh:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        ent_ed = tk.Entry(r_ed, textvariable=self.v_edit_cue, bg=p['input_bg'], fg=p['text_primary'],
                          insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -11))
        ent_ed.pack(side='left', fill='x', expand=True, padx=(6, 0), ipady=3)
        ent_ed.bind('<KeyRelease>', self._on_edit_cue_live)

        # Progress & Green Completion Banner
        self.done_card = tk.Frame(right, bg=p['accent_bg'], padx=12, pady=6,
                                  highlightthickness=1, highlightbackground=p['status_ok'])
        self.done_card.pack(fill='x', pady=(0, 4))
        r_dc = tk.Frame(self.done_card, bg=p['accent_bg']); r_dc.pack(fill='x')
        self.done_title = tk.Label(r_dc, text='Sẵn sàng bóc phụ đề', bg=p['accent_bg'], fg=p['text_primary'],
                                   font=('Segoe UI Semibold', -11), anchor='w')
        self.done_title.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(r_dc, text='0%', bg=p['accent_bg'], fg=p['accent'], font=('Segoe UI Semibold', -11))
        self.pct_lbl.pack(side='right')
        self.pb = ttk.Progressbar(self.done_card, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=(4, 4))
        self.done_body = tk.Label(self.done_card, text='Chọn nguồn âm thanh và bấm "Bắt đầu bóc phụ đề".',
                                  bg=p['accent_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w', justify='left')
        self.done_body.pack(fill='x')

        # Collapsible Nhật ký xử lý
        self.btn_log = tk.Button(right, text='▸  Nhật ký xử lý', command=self._toggle_log, anchor='w',
                                 bg=p['card_bg'], fg=p['text_secondary'], bd=0, padx=8, pady=4,
                                 cursor='hand2', font=('Segoe UI Semibold', -10))
        self.btn_log.pack(fill='x')
        self.log_box = tk.Text(right, height=4, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                               font=('Consolas', -10), wrap='word', state='disabled')

    def _apply_tv_style(self):
        p = self.tm.colors
        st = ttk.Style(self)
        try:
            st.theme_use('clam')
        except Exception:
            pass
        st.configure('DMStt.Treeview', background=p['main_panel_bg'], fieldbackground=p['main_panel_bg'],
                     foreground=p['text_primary'], borderwidth=0, rowheight=26, font=('Segoe UI', -11))
        st.map('DMStt.Treeview', background=[('selected', p['accent_bg'])], foreground=[('selected', p['text_primary'])])
        st.configure('DMStt.Treeview.Heading', background=p['secondary_panel_bg'], foreground=p['text_secondary'],
                     relief='flat', font=('Segoe UI Semibold', -10))

    def _draw_waveform(self):
        cv = self.wave_cv
        cv.delete('all')
        w = max(120, cv.winfo_width())
        h = max(40, cv.winfo_height())
        p = self.tm.colors
        acc = p['accent']
        cv.create_line(0, h // 2, w, h // 2, fill=p['divider'], width=1)
        raw_peaks = getattr(self.ui, 'wave', None)
        peaks = raw_peaks if (raw_peaks is not None and len(raw_peaks) > 0) else None
        n_bars = max(40, min(140, w // 4))
        for i in range(n_bars):
            x = int(i * (w / n_bars)) + 2
            amp = 0.25
            if peaks is not None:
                try:
                    item = peaks[int(i * len(peaks) / n_bars)]
                    if isinstance(item, (tuple, list)):
                        val = max((abs(float(v)) for v in item), default=0.1)
                    else:
                        val = abs(float(item))
                    amp = min(1.0, max(0.08, val))
                except Exception:
                    amp = 0.25
            else:
                import math
                amp = 0.22 + 0.58 * abs(math.sin(i * 0.37) * math.cos(i * 0.13))
            bh = max(4, int(amp * (h * 0.42)))
            cv.create_line(x, h // 2 - bh, x, h // 2 + bh, fill=acc, width=2)

    def _toggle_play(self):
        self.ui.toggle()
        self.btn_play.configure(text='⏸' if self.ui.playing else '▶')

    def _toggle_log(self):
        self._log_open = not self._log_open
        self.btn_log.configure(text=('▾  Nhật ký xử lý' if self._log_open else '▸  Nhật ký xử lý'))
        if self._log_open:
            self.log_box.pack(fill='x', pady=(4, 0))
        else:
            self.log_box.pack_forget()

    def _log(self, msg):
        if not msg:
            return
        self.log_box.configure(state='normal')
        self.log_box.insert('end', msg + '\n')
        self.log_box.see('end')
        self.log_box.configure(state='disabled')

    def _refresh_sub_list(self):
        self.tv.delete(*self.tv.get_children())
        cues = C.subtitles(self.ui.m, self.v_track.get())
        self.cnt_badge.configure(text=f'{len(cues)} dòng')
        for c in cues:
            self.tv.insert('', 'end', iid=c['id'], values=(_fmt_tc(c['a']), (c.get('text') or '').replace('\n', ' ')[:95]))

    def _on_sel_cue(self, _e=None):
        sel = self.tv.selection()
        if not sel:
            return
        self._sel_cue_id = sel[0]
        c = next((x for x in C.subtitles(self.ui.m, self.v_track.get()) if x['id'] == self._sel_cue_id), None)
        if c:
            self.v_edit_cue.set(c.get('text', ''))
            self.ui.at = c['a']
            self.tc_lbl.configure(text=f'{_fmt_tc(c["a"])} / {_fmt_tc(self.ui.m.get("dur", 0))}')

    def _on_edit_cue_live(self, _e=None):
        if not self._sel_cue_id:
            return
        c = next((x for x in C.subtitles(self.ui.m, self.v_track.get()) if x['id'] == self._sel_cue_id), None)
        if c:
            nt = self.v_edit_cue.get()
            c['text'] = nt
            c['manual'] = True
            if self.tv.exists(c['id']):
                self.tv.item(c['id'], values=(_fmt_tc(c['a']), nt[:95]))
            if hasattr(self.ui, '_update_tl_clip_label_inplace'):
                self.ui._update_tl_clip_label_inplace(c)

    # =========================================================================
    # SOURCE, MODELS, RUN & STATES
    # =========================================================================
    def _on_source_kind_change(self):
        if self.v_source_kind.get() == 'Tệp ngoài...' and not self.external_file:
            self._pick_external_file()
        self._refresh_source_info()

    def _pick_external_file(self):
        p = fd.askopenfilename(parent=self, filetypes=[('Audio / Video', '*.mp4 *.mov *.mkv *.webm *.wav *.mp3 *.m4a *.flac')])
        if p:
            self.external_file = p
            self.v_source_kind.set('Tệp ngoài...')
            self._refresh_source_info()

    def _resolve_source_and_range(self):
        m = self.ui.m
        c = self.target_clip or (self.ui.current() if self.ui.current() and self.ui.current()['k'] in ('V1', 'A2', 'A3') else None)
        sk = self.v_source_kind.get()
        src = self.external_file if sk == 'Tệp ngoài...' else ((c.get('file') if c else '') or m.get('file', ''))
        dur = max(100, int(m.get('dur', 0)))
        sc = self.v_scope.get()
        if sc == 'Clip đang chọn' and c is not None:
            tl_a, tl_b = int(c['a']), int(c['b'])
            src_in, spd, cid = int(c.get('in', 0)), float(c.get('speed', 1.0)), c['id']
        elif sc == 'Vùng In/Out' and m.get('out', 0) > m.get('in', 0):
            tl_a, tl_b, src_in, spd, cid = int(m['in']), int(m['out']), int(m['in']), 1.0, ''
        else:
            tl_a, tl_b, src_in, spd, cid = 0, dur, 0, 1.0, ''
        return src, tl_a, tl_b, src_in, max(100, round((tl_b - tl_a) * spd)), spd, cid

    def _refresh_source_info(self):
        src, tl_a, tl_b, _sin, _sdur, spd, _cid = self._resolve_source_and_range()
        self.range_lbl.configure(text=f'{E.stamp(tl_a)} → {E.stamp(tl_b)} ({spd:g}×)')
        if not src:
            self.meta_lbl.configure(text='Chưa có video/audio nguồn.')
            return
        meta = self._SS.probe_audio_metadata(src)
        if not meta['ok']:
            self.meta_lbl.configure(text=f"⚠ {meta['error']}", fg=self.tm.colors['status_err'])
        else:
            s0 = meta['streams'][0]
            self.meta_lbl.configure(
                text=f"{meta['name']} • {E.stamp(meta['dur_ms'])} • {s0['codec'].upper()} {s0['sample_rate']}Hz",
                fg=self.tm.colors['text_muted'],
            )

    def _refresh_models(self):
        self._models_list = self._SS.discover_models(self.v_engine.get(), self.ui)
        labels = [m['label'] for m in self._models_list]
        self.cb_mod['values'] = labels
        pick = next((m['label'] for m in self._models_list if m['name'] == self.prefs.get('model') and m['ready']), None)
        if not pick:
            pick = next((m['label'] for m in self._models_list if m['ready']), labels[0] if labels else '')
        self.v_model.set(pick)

    def _selected_model(self):
        lbl = self.v_model.get()
        return next((m for m in self._models_list if m['label'] == lbl), None)

    def _set_state(self, st):
        self.state = st
        p = self.tm.colors
        for w in self.btn_bar.winfo_children():
            w.destroy()

        def mk(text, cmd, accent=False, danger=False, outline=False):
            if danger:
                bg, fg, hl = p['status_err'], '#FFFFFF', 0
            elif accent:
                bg, fg, hl = p['accent'], p['active_button_text'], 0
            elif outline:
                bg, fg, hl = p['title_bar_bg'], p['text_primary'], 1
            else:
                bg, fg, hl = p['card_bg'], p['text_primary'], 0
            b = tk.Button(
                self.btn_bar, text=text, command=cmd, bg=bg, fg=fg,
                activebackground=p['accent_hover'] if accent else p['hover_bg'],
                bd=0, highlightthickness=hl, highlightbackground=p['border_primary'],
                padx=16, pady=8, cursor='hand2', font=('Segoe UI Semibold', -11),
            )
            b.pack(side='left', padx=(8, 0))
            return b

        badge_map = {
            'idle': ('● Sẵn sàng', p['accent_bg'], p['status_ok']),
            'running': ('● Đang bóc…', p['accent_bg'], p['accent']),
            'stopped': ('● Đã dừng', p['card_bg'], p['status_warn']),
            'done': ('● Hoàn tất', p['accent_bg'], p['status_ok']),
            'partial': ('● Hoàn thành một phần', p['card_bg'], p['status_warn']),
            'failed': ('● Thất bại', p['card_bg'], p['status_err']),
        }
        bt, bbg, bfg = badge_map.get(st, badge_map['idle'])
        self.state_badge.configure(text=bt, bg=bbg, fg=bfg)

        if st == 'idle':
            mk('Đóng', self._on_close_btn)
            mk('▶  Bắt đầu bóc phụ đề', self.start_stt, accent=True)
        elif st == 'running':
            mk('Thu nhỏ chạy nền', self.withdraw)
            mk('Dừng', self.stop_stt, danger=True)
        elif st == 'done':
            trk = (self.last_report or {}).get('track') or self.v_track.get()
            n_real = len(C.subtitles(self.ui.m, trk)) or int((self.last_report or {}).get('added', 0))
            mk('Đóng', self._on_close_btn)
            mk('↻ Bóc lại toàn bộ', self._reboc_all, outline=True)
            mk(f'Dịch toàn bộ {n_real} dòng', self._open_translate_after_stt, accent=True)
        elif st == 'partial':
            mk('Đóng', self._on_close_btn)
            mk('↻ Bóc lại toàn bộ', self._reboc_all, outline=True)
            mk('Dịch toàn bộ', self._open_translate_after_stt, accent=True)
        else:
            mk('Đóng', self._on_close_btn)
            mk('Thử lại', self.start_stt, accent=True)

    def _reboc_all(self):
        self.v_conflict.set('Ghi đè Track hiện tại' if 'Ghi đè Track hiện tại' in self._SS.CONFLICT_MODES else self._SS.CONFLICT_MODES[0])
        self.start_stt()

    def _open_translate_after_stt(self):
        trk = (self.last_report or {}).get('track') or self.v_track.get()
        cues = C.subtitles(self.ui.m, trk)
        first_c = cues[0] if cues else None
        self._on_close_btn()
        import translator_studio as TR
        dlg = TR.open_manual_translator(self.ui, target_clip=first_c)
        if dlg and dlg.winfo_exists():
            dlg.v_src.set(trk)
            dlg._refresh_tracks()
            dlg._update_scope_ui()
            dlg._refresh_table()

    def start_stt(self):
        if self.runner and self.runner.running:
            return
        src, tl_a, tl_b, src_in, src_dur, spd, cid = self._resolve_source_and_range()
        if not src:
            mb.showwarning('Thiếu nguồn', 'Hãy mở video hoặc chọn tệp audio/video trước.', parent=self)
            return
        mod = self._selected_model()
        if not mod or not mod['ready']:
            mb.showwarning('Model chưa sẵn sàng', f"Model đang chọn chưa sẵn sàng ({mod['status'] if mod else 'Chưa chọn'}).", parent=self)
            return
        if self.v_save_def.get():
            self._SS.save_stt_prefs({
                'language': self.v_lang.get(), 'engine': self.v_engine.get(), 'model': mod['name'],
                'device': self.v_device.get(), 'target_track': self.v_track.get(),
                'conflict_mode': self.v_conflict.get(), 'clean_stt': bool(self.v_clean.get()),
                'protect_manual': bool(self.v_protect_manual.get()), 'save_default': True,
                'auto_close': bool(self.v_auto_close.get()),
            })
        lang_code = dict(self._SS.LANGUAGES).get(self.v_lang.get(), 'auto')
        cfg = {
            'source_file': src, 'stream_idx': 0,
            'tl_start_ms': tl_a, 'tl_end_ms': tl_b,
            'src_in_ms': src_in, 'src_dur_ms': src_dur, 'speed': spd,
            'source_clip_id': cid, 'lang_code': lang_code, 'engine': self.v_engine.get(),
            'model_name': mod['name'], 'model_path': mod['path'],
            'device': self.v_device.get(), 'target_track': self.v_track.get(),
            'conflict_mode': self.v_conflict.get(), 'clean_stt': bool(self.v_clean.get()),
            'protect_manual': bool(self.v_protect_manual.get()),
        }
        self.log_box.configure(state='normal'); self.log_box.delete('1.0', 'end'); self.log_box.configure(state='disabled')
        self.pb['value'] = 2; self.pct_lbl.configure(text='2%')
        self._set_state('running')
        self.runner = self._SS.STTJobRunner(self.ui, cfg, on_progress=self._on_progress, on_done=self._on_done, on_error=self._on_error)
        self.runner.start()

    def stop_stt(self):
        if self.runner and self.runner.running:
            self.runner.cancel()
            self._log('Đang yêu cầu dừng tác vụ STT…')

    def _on_progress(self, _step, pct, stage, log_msg, count, elapsed):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct
        self.pct_lbl.configure(text=f'{pct}%')
        self.done_title.configure(text=stage)
        self.stats_lbl.configure(text=f'Thời gian: {elapsed:.1f}s • {count} câu')
        if log_msg:
            self._log(log_msg)

    def _on_done(self, report):
        self.last_report = report
        if not self.winfo_exists():
            return
        self.pb['value'] = 100
        self.pct_lbl.configure(text='100%')
        tot = int(report.get('total', 0))
        added = int(report.get('added', 0))
        trk = report.get('track', self.v_track.get())
        self.stats_lbl.configure(text=f"Thời gian: {report['elapsed']:.1f}s • {added}/{tot} câu")
        self.done_title.configure(text='✓ Bóc phụ đề hoàn tất', fg=self.tm.colors['status_ok'])
        self.done_body.configure(text=(
            f"✓ Đã cập nhật {added}/{tot} câu vào Timeline (Track {trk})\n"
            f"✓ Sẵn sàng chỉnh sửa • Model: {report['model']}"
        ))
        self._refresh_sub_list()
        self._log(f"✓ Hoàn tất 6/6 bước trong {report['elapsed']:.1f}s — Track {trk} (+{added}/{tot} câu).")
        is_clean_ok = (int(report.get('errors', 0)) == 0 and added > 0)
        self._set_state('done' if report.get('errors', 0) == 0 else 'partial')
        if self.v_auto_close.get() and is_clean_ok:
            self.after(250, self._on_close_btn)

    def _on_error(self, err):
        self.last_error = err
        if not self.winfo_exists():
            return
        if err == '__CANCELLED__':
            self.done_title.configure(text='Đã dừng theo yêu cầu người dùng.', fg=self.tm.colors['status_warn'])
            self._set_state('stopped')
        else:
            self.done_title.configure(text='Lỗi khi bóc phụ đề STT.', fg=self.tm.colors['status_err'])
            self._log('✖ Lỗi: ' + err)
            self._set_state('failed')

    def _on_theme_changed(self, _tm=None):
        if not self.winfo_exists():
            return
        p = self.tm.colors
        try:
            self._apply_tv_style()
            self.configure(bg=p['app_bg'])
            self._body.configure(bg=p['app_bg'])
            for w in (self._hdr, self.footer, self._chk_wrap, self.btn_bar):
                w.configure(bg=p['title_bar_bg'])
            self._left.configure(bg=p['main_panel_bg'], highlightbackground=p['border_secondary'])
            self._right.configure(bg=p['secondary_panel_bg'], highlightbackground=p['border_secondary'])
            self.wave_cv.configure(bg=p['app_bg'], highlightbackground=p['border_secondary'])
            self.done_card.configure(bg=p['accent_bg'], highlightbackground=p['status_ok'])
            self._draw_waveform()
            self._set_state(self.state)
        except Exception:
            pass

    def _on_close_btn(self):
        if self.runner and self.runner.running:
            self.withdraw()
            self.ui.status('STT đang chạy nền — nhấn Bóc phụ đề để mở lại')
            return
        self.ui.stt_win = None
        self.destroy()
        try:
            self.ui.r.focus_set()
        except Exception:
            pass
