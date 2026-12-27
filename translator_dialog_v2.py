"""DM Tun VN • Professional 2-Column Manual Subtitle Translator Dialog (1120x740).
- Left Column (38%): Track, Scope (Default: ALL TRACK!), Output (Default: Overwrite Source),
  Languages (12 langs + multi-cue auto-detect), AI Provider/Model + Sync/Test, Speed Mode, Options
- Right Column (62%): 56+ Visual Style Cards (3x2 16:9 grid, accent-insensitive search, 7 categories, Custom Style CRUD),
  Extra Instructions (+ Save/Load/Delete Presets), Live Sample Translation Preview (editable + 1-cue API test)
- Live 6-Step Progress Panel + Fixed Footer with live cue count + 100% Theme Manager sync."""
from copy import deepcopy
import threading
import tkinter as tk
from tkinter import messagebox as mb, simpledialog, ttk

import chatgpt_account_dialog
import translation_styles as TS
from studio_core import subtitles


class ManualTranslatorDialog(tk.Toplevel):
    """DM | Dịch phụ đề thủ công — 2-Column Modern Professional Window."""

    def __init__(self, ui, target_clip=None):
        import translator_studio as TR
        self._TR = TR
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title('DM | Dịch phụ đề thủ công')
        self.transient(ui.r)
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)

        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(1120, max(860, sw - 60)), min(740, max(580, sh - 80))
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(860, 580)

        self.target_clip = target_clip
        self.prefs = TR.load_trans_prefs()
        self.runner = None
        self.state = 'idle'
        self.last_report = None
        self._card_photos = []
        self._active_cat = 'Phim'
        self._search_timer = None
        self._sample_idx = 0
        self._sample_testing = False
        self._adv_open = False
        self._prog_visible = False

        # Determine initial source track
        t_init = 'S1'
        if target_clip and target_clip.get('k') in ('S1', 'S2', 'T1'):
            t_init = target_clip['k']
        elif not subtitles(ui.m, 'S1') and subtitles(ui.m, 'S2'):
            t_init = 'S2'

        # Core state variables (Default Scope = 'Toàn bộ Track', Default Output = 'Thay thế Track nguồn bằng bản dịch')
        self.v_src = tk.StringVar(value=t_init)
        self.v_scope = tk.StringVar(value='Toàn bộ Track')
        self.v_out_mode = tk.StringVar(value='overwrite')  # 'overwrite' | 'new_track'
        self.v_src_lang = tk.StringVar(value=self.prefs.get('src_lang', 'Tự phát hiện'))
        if self.v_src_lang.get() not in TS.ALL_SRC_LANGS:
            self.v_src_lang.set('Tự phát hiện')
        self.v_dst_lang = tk.StringVar(value=self.prefs.get('dst_lang', 'Tiếng Việt'))
        if self.v_dst_lang.get() not in TS.ALL_DST_LANGS:
            self.v_dst_lang.set('Tiếng Việt')

        self.v_provider = tk.StringVar(value=self.prefs.get('provider', 'Google Gemini'))
        self.v_model = tk.StringVar(value=self.prefs.get('model', 'gemini-2.5-flash'))
        self.v_speed_mode = tk.StringVar(value=self._norm_speed(self.prefs.get('speed_mode', 'Cân bằng')))
        self.v_style = tk.StringVar(value=self._norm_style(self.prefs.get('style', 'Tự nhiên')))
        self.v_search = tk.StringVar(value='')

        self.v_opt_cps = tk.BooleanVar(value=bool(self.prefs.get('opt_cps', True)))
        self.v_max_cps = tk.IntVar(value=int(self.prefs.get('max_cps', 19)))
        self.v_detect_chars = tk.BooleanVar(value=bool(self.prefs.get('detect_chars', True)))
        self.v_post_clean = tk.BooleanVar(value=bool(self.prefs.get('post_clean', True)))
        self.v_protect_manual = tk.BooleanVar(value=bool(self.prefs.get('protect_manual', True)))
        self.v_ai_review = tk.BooleanVar(value=bool(self.prefs.get('ai_review', False)))
        self.v_use_cache = tk.BooleanVar(value=bool(self.prefs.get('use_cache', True)))
        self.v_workers = tk.StringVar(value=str(self.prefs.get('workers', 'Auto')))
        self.v_save_def = tk.BooleanVar(value=bool(self.prefs.get('save_default', False)))
        self.v_inst_preset = tk.StringVar(value='')

        self._build_ui()
        self._refresh_tracks()
        self._on_provider_change(init=True)
        self._render_style_grid()
        self._refresh_sample_preview()
        self._update_scope_ui()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _norm_speed(self, s):
        m = {'Siêu nhanh': 'Nhanh', 'Chính xác cao': 'Chuyên sâu', 'Kiểm duyệt': 'Chuyên sâu'}
        s = m.get(s, s)
        return s if s in ('Nhanh', 'Cân bằng', 'Chuyên sâu', 'Tùy chỉnh') else 'Cân bằng'

    def _norm_style(self, s):
        m = {'Hội thoại tự nhiên': 'Tự nhiên', 'Phim Trung hiện đại': 'Hiện đại', 'Tiên hiệp': 'Tu tiên', 'Gia đình': 'Drama gia đình'}
        return m.get(s, s or 'Tự nhiên')

    # =========================================================================
    # UI BUILDER (2-COLUMN 38% / 62% MATCHING REFERENCE MOCKUP)
    # =========================================================================
    def _build_ui(self):
        p = self.tm.colors

        # ---------- HEADER ----------
        hdr = tk.Frame(self, bg=p['title_bar_bg'], padx=16, pady=10)
        hdr.pack(fill='x')
        self.tm.register(hdr, bg='title_bar_bg')
        tk.Label(hdr, text='DM', bg=p['accent'], fg='#FFFFFF', font=('Segoe UI Bold', -13),
                 padx=8, pady=2).pack(side='left')
        tk.Label(hdr, text='  |  Dịch phụ đề thủ công', bg=p['title_bar_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -16)).pack(side='left')
        tk.Button(hdr, text='✕', command=self._on_close, bg=p['title_bar_bg'], fg=p['text_secondary'],
                  activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                  bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -13)).pack(side='right')
        self.badge = tk.Label(hdr, text='Sẵn sàng', bg=p['accent_bg'], fg=p['status_ok'],
                              font=('Segoe UI Semibold', -10), padx=10, pady=3)
        self.badge.pack(side='right', padx=(0, 8))

        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # ---------- FIXED FOOTER (PACKED BOTTOM FIRST) ----------
        tk.Frame(self, bg=p['divider'], height=1).pack(side='bottom', fill='x')
        foot = tk.Frame(self, bg=p['title_bar_bg'], padx=18, pady=11)
        foot.pack(side='bottom', fill='x')
        self.tm.register(foot, bg='title_bar_bg')

        tk.Checkbutton(foot, text='Lưu cấu hình mặc định', variable=self.v_save_def,
                       bg=p['title_bar_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
                       activebackground=p['title_bar_bg'], font=('Segoe UI', -11)).pack(side='left')

        self.btn_start = tk.Button(foot, text='▶  Bắt đầu dịch', command=self._start_translation,
                                   bg=p['accent'], fg=p['active_button_text'], activebackground=p['accent_hover'],
                                   bd=0, padx=22, pady=8, cursor='hand2', font=('Segoe UI Semibold', -12))
        self.btn_start.pack(side='right')
        self.btn_close = tk.Button(foot, text='Đóng', command=self._on_close,
                                   bg=p['card_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
                                   bd=0, padx=18, pady=8, cursor='hand2', font=('Segoe UI Semibold', -11))
        self.btn_close.pack(side='right', padx=(0, 8))
        self.btn_retry = tk.Button(foot, text='↻ Dịch lại câu lỗi', command=self._retry_failed_only,
                                   bg=p['card_bg'], fg=p['status_warn'], bd=0, padx=14, pady=8, cursor='hand2',
                                   font=('Segoe UI Semibold', -11))
        self.btn_edit_tl = tk.Button(foot, text='Chỉnh sửa trên Timeline', command=self._on_close,
                                     bg=p['status_ok'], fg='#0D1117', bd=0, padx=16, pady=8, cursor='hand2',
                                     font=('Segoe UI Semibold', -11))

        # ---------- PROGRESS BAR AREA (SHOWN WHEN TRANSLATING) ----------
        self.prog_wrap = tk.Frame(self, bg=p['secondary_panel_bg'], padx=18, pady=8)
        r_pr = tk.Frame(self.prog_wrap, bg=p['secondary_panel_bg']); r_pr.pack(fill='x')
        self.stage_lbl = tk.Label(r_pr, text='', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                                  font=('Segoe UI Semibold', -11), anchor='w')
        self.stage_lbl.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(r_pr, text='0%', bg=p['secondary_panel_bg'], fg=p['accent'],
                                font=('Segoe UI Semibold', -11))
        self.pct_lbl.pack(side='right')
        self.pb = ttk.Progressbar(self.prog_wrap, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=(4, 4))
        self.log_txt = tk.Text(self.prog_wrap, height=3, bg=p['input_bg'], fg=p['text_secondary'],
                               bd=0, font=('Consolas', -10), wrap='word', state='disabled')
        self.log_txt.pack(fill='x')

        # ---------- MAIN 2-COLUMN WORKSPACE (38% LEFT / 62% RIGHT) ----------
        main = tk.Frame(self, bg=p['modal_bg'], padx=16, pady=12)
        main.pack(fill='both', expand=True)
        self.tm.register(main, bg='modal_bg')
        main.columnconfigure(0, weight=38, uniform='cols')
        main.columnconfigure(1, weight=62, uniform='cols')
        main.rowconfigure(0, weight=1)

        # ===== LEFT COLUMN: CẤU HÌNH DỊCH (38%) =====
        left = tk.Frame(main, bg=p['secondary_panel_bg'], padx=14, pady=12,
                        highlightthickness=1, highlightbackground=p['border_secondary'])
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        self.tm.register(left, bg='secondary_panel_bg')
        self._build_left_column(left, p)

        # ===== RIGHT COLUMN: PHONG CÁCH DỊCH + CHỈ DẪN + XEM THỬ (62%) =====
        right = tk.Frame(main, bg=p['secondary_panel_bg'], padx=14, pady=12,
                         highlightthickness=1, highlightbackground=p['border_secondary'])
        right.grid(row=0, column=1, sticky='nsew')
        self.tm.register(right, bg='secondary_panel_bg')
        self._build_right_column(right, p)

    def _build_left_column(self, col, p):
        tk.Label(col, text='⚙  Cấu hình dịch', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14), anchor='w').pack(fill='x', pady=(0, 10))

        # 4.1 Track phụ đề
        tk.Label(col, text='Track phụ đề', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
        self.v_src_disp = tk.StringVar()
        self.cb_src = ttk.Combobox(col, textvariable=self.v_src_disp, state='readonly')
        self.cb_src.pack(fill='x', pady=(3, 9))
        self.cb_src.bind('<<ComboboxSelected>>', self._on_track_select)

        # 4.2 Phạm vi dịch (Default = Toàn bộ Track!)
        tk.Label(col, text='Phạm vi dịch', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
        r_sc = tk.Frame(col, bg=p['secondary_panel_bg'])
        r_sc.pack(fill='x', pady=(3, 4))
        self.rb_all = tk.Radiobutton(
            r_sc, text='Toàn bộ 0 dòng', variable=self.v_scope, value='Toàn bộ Track',
            command=self._update_scope_ui, bg=p['secondary_panel_bg'], fg=p['text_primary'],
            selectcolor=p['accent'], activebackground=p['secondary_panel_bg'], font=('Segoe UI Semibold', -11),
        )
        self.rb_all.pack(side='left', padx=(0, 10))
        self.rb_sel = tk.Radiobutton(
            r_sc, text='0 dòng đang chọn', variable=self.v_scope, value='Các dòng được chọn',
            command=self._update_scope_ui, bg=p['secondary_panel_bg'], fg=p['text_primary'],
            selectcolor=p['accent'], activebackground=p['secondary_panel_bg'], font=('Segoe UI', -11),
        )
        self.rb_sel.pack(side='left')

        # Extra scope selector
        self.cb_scope_ex = ttk.Combobox(
            col, textvariable=self.v_scope, state='readonly',
            values=['Toàn bộ Track', 'Các dòng được chọn', 'Từ câu hiện tại đến cuối Track',
                    'Chỉ dòng chưa dịch', 'Chỉ dòng lỗi', 'Theo khoảng thời gian'],
        )
        self.cb_scope_ex.pack(fill='x', pady=(0, 9))
        self.cb_scope_ex.bind('<<ComboboxSelected>>', lambda _e: self._update_scope_ui())

        # 4.3 Đầu ra (Default = Ghi đè Track hiện tại!)
        tk.Label(col, text='Đầu ra', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
        r_out = tk.Frame(col, bg=p['secondary_panel_bg'])
        r_out.pack(fill='x', pady=(3, 9))
        self.rb_ovr = tk.Radiobutton(
            r_out, text='Ghi đè S1', variable=self.v_out_mode, value='overwrite',
            bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
            activebackground=p['secondary_panel_bg'], font=('Segoe UI Semibold', -11),
        )
        self.rb_ovr.pack(side='left', padx=(0, 14))
        self.rb_new = tk.Radiobutton(
            r_out, text='Tạo track mới', variable=self.v_out_mode, value='new_track',
            bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
            activebackground=p['secondary_panel_bg'], font=('Segoe UI', -11),
        )
        self.rb_new.pack(side='left')

        # 4.4 Ngôn ngữ (12 languages + multi-cue auto-detect)
        tk.Label(col, text='Ngôn ngữ', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
        r_lg = tk.Frame(col, bg=p['secondary_panel_bg'])
        r_lg.pack(fill='x', pady=(3, 9))
        ttk.Combobox(r_lg, textvariable=self.v_src_lang, values=list(TS.ALL_SRC_LANGS), state='readonly', width=14).pack(side='left', fill='x', expand=True)
        tk.Label(r_lg, text=' → ', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI Bold', -11)).pack(side='left')
        ttk.Combobox(r_lg, textvariable=self.v_dst_lang, values=list(TS.ALL_DST_LANGS), state='readonly', width=13).pack(side='left', fill='x', expand=True)

        # 5. Model dịch AI + Sync + Test
        r_ml = tk.Frame(col, bg=p['secondary_panel_bg']); r_ml.pack(fill='x')
        tk.Label(r_ml, text='Model dịch', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        self.api_status_lbl = tk.Label(r_ml, text='', bg=p['secondary_panel_bg'], fg=p['status_ok'],
                                       font=('Segoe UI', -9))
        self.api_status_lbl.pack(side='right')

        cb_prov = ttk.Combobox(col, textvariable=self.v_provider, state='readonly',
                               values=['Google Gemini', 'ChatGPT Account (Không cần API Key)', 'OpenAI API'])
        cb_prov.pack(fill='x', pady=(3, 4))
        cb_prov.bind('<<ComboboxSelected>>', lambda _e: self._on_provider_change())

        r_md = tk.Frame(col, bg=p['secondary_panel_bg']); r_md.pack(fill='x', pady=(0, 9))
        self.cb_model = ttk.Combobox(r_md, textvariable=self.v_model, state='readonly')
        self.cb_model.pack(side='left', fill='x', expand=True, padx=(0, 4))
        tk.Button(r_md, text='↻', command=self._sync_models, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -11)).pack(side='left', padx=(0, 3))
        tk.Button(r_md, text='Kiểm tra', command=self._test_connection, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=7, pady=3, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='left')

        # 6. Chế độ hiệu suất dịch: [Nhanh] [Cân bằng] [Chuyên sâu] [Tùy chỉnh]
        tk.Label(col, text='Chế độ hiệu suất', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x')
        r_sp = tk.Frame(col, bg=p['secondary_panel_bg']); r_sp.pack(fill='x', pady=(3, 9))
        self._speed_btns = {}
        for sp_k in ('Nhanh', 'Cân bằng', 'Chuyên sâu', 'Tùy chỉnh'):
            b = tk.Button(r_sp, text=sp_k, command=lambda k0=sp_k: self._set_speed_mode(k0),
                          bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10))
            b.pack(side='left', fill='x', expand=True, padx=1)
            self._speed_btns[sp_k] = b
        self._style_speed_btns()

        # 16. Tùy chọn cốt lõi
        tk.Label(col, text='Tùy chọn', bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x', pady=(0, 2))
        for var, txt in [
            (self.v_opt_cps, 'Tối ưu CPS (độ dài đọc lồng tiếng)'),
            (self.v_detect_chars, 'Nhận diện nhân vật & đồng bộ xưng hô'),
            (self.v_post_clean, 'Làm sạch bản dịch & rà câu thiếu'),
            (self.v_protect_manual, 'Bảo vệ câu đã chỉnh sửa thủ công'),
        ]:
            tk.Checkbutton(col, text=txt, variable=var, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                           selectcolor=p['accent'], activebackground=p['secondary_panel_bg'],
                           font=('Segoe UI', -10), anchor='w').pack(fill='x', pady=1)

        # Compact custom tuning row
        r_tu = tk.Frame(col, bg=p['secondary_panel_bg']); r_tu.pack(fill='x', pady=(5, 0))
        tk.Label(r_tu, text='CPS tối đa:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        tk.Spinbox(r_tu, from_=12, to=28, textvariable=self.v_max_cps, width=4, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=(4, 10))
        tk.Label(r_tu, text='Luồng:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        ttk.Combobox(r_tu, textvariable=self.v_workers, values=['Auto', '1', '2', '3', '4'], state='readonly', width=5).pack(side='left', padx=4)

    def _build_right_column(self, col, p):
        # 7. Header: Phong cách dịch + Search bar (accent-insensitive)
        r_hdr = tk.Frame(col, bg=p['secondary_panel_bg'])
        r_hdr.pack(fill='x', pady=(0, 6))
        tk.Label(r_hdr, text='🎬  Phong cách dịch', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')

        s_wrap = tk.Frame(r_hdr, bg=p['input_bg'], highlightthickness=1, highlightbackground=p['input_border'])
        s_wrap.pack(side='right')
        tk.Label(s_wrap, text='🔍', bg=p['input_bg'], fg=p['text_muted'], padx=6).pack(side='left')
        ent_s = tk.Entry(s_wrap, textvariable=self.v_search, width=22, bg=p['input_bg'], fg=p['text_primary'],
                         insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -11))
        ent_s.pack(side='left', ipady=4, padx=(0, 6))
        self.v_search.trace_add('write', self._on_search_change)

        # Category Tabs
        r_cat = tk.Frame(col, bg=p['secondary_panel_bg'])
        r_cat.pack(fill='x', pady=(0, 6))
        self._cat_btns = {}
        self._cat_lines = {}
        for cat in TS.STYLE_CATEGORIES:
            cf = tk.Frame(r_cat, bg=p['secondary_panel_bg'])
            cf.pack(side='left', padx=(0, 4))
            b = tk.Button(cf, text=cat, command=lambda c0=cat: self._select_category(c0),
                          bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                          activebackground=p['hover_bg'], bd=0, padx=7, pady=4, cursor='hand2',
                          font=('Segoe UI Semibold', -10))
            b.pack()
            ln = tk.Frame(cf, bg=p['secondary_panel_bg'], height=2)
            ln.pack(fill='x')
            self._cat_btns[cat] = b
            self._cat_lines[cat] = ln
        tk.Button(r_cat, text='+ Tạo', command=self._create_custom_style, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='right')

        # 3x2 Visual Thumbnail Grid (scrollable cleanly)
        grid_wrap = tk.Frame(col, bg=p['secondary_panel_bg'], height=224)
        grid_wrap.pack(fill='both', expand=True, pady=(0, 8))
        grid_wrap.pack_propagate(False)
        self._g_cv = tk.Canvas(grid_wrap, bg=p['secondary_panel_bg'], highlightthickness=0, bd=0)
        g_sb = ttk.Scrollbar(grid_wrap, orient='vertical', command=self._g_cv.yview)
        self._g_cv.configure(yscrollcommand=g_sb.set)
        g_sb.pack(side='right', fill='y')
        self._g_cv.pack(side='left', fill='both', expand=True)
        self._g_inner = tk.Frame(self._g_cv, bg=p['secondary_panel_bg'])
        self._g_win = self._g_cv.create_window((0, 0), window=self._g_inner, anchor='nw')
        self._g_inner.bind('<Configure>', lambda _e: self._g_cv.configure(scrollregion=self._g_cv.bbox('all')))
        self._g_cv.bind('<Configure>', lambda e: self._g_cv.itemconfigure(self._g_win, width=e.width))
        self._g_cv.bind('<MouseWheel>', lambda e: self._g_cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

        # 11. Chỉ dẫn bổ sung + Preset manager
        r_ih = tk.Frame(col, bg=p['secondary_panel_bg']); r_ih.pack(fill='x', pady=(2, 3))
        tk.Label(r_ih, text='💬  Chỉ dẫn bổ sung', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        tk.Button(r_ih, text='+ Lưu mẫu', command=self._save_inst_preset, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=7, pady=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='right')
        self.cb_inst = ttk.Combobox(r_ih, textvariable=self.v_inst_preset, state='readonly', width=20,
                                    values=list(TS.load_instruction_presets().keys()))
        self.cb_inst.pack(side='right', padx=(0, 4))
        self.cb_inst.bind('<<ComboboxSelected>>', self._apply_inst_preset)

        self.txt_extra = tk.Text(col, height=2, bg=p['input_bg'], fg=p['text_primary'],
                                 insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                                 highlightbackground=p['input_border'], padx=8, pady=5, wrap='word',
                                 font=('Segoe UI', -11))
        self.txt_extra.pack(fill='x', pady=(0, 8))
        init_ctx = (self.ui.m.get('context') or '').strip()
        if init_ctx:
            self.txt_extra.insert('1.0', init_ctx)
        else:
            self.txt_extra.insert('1.0', 'Xưng hô anh – em, lời thoại tự nhiên.')

        # 12. Xem thử bản dịch (Live Sample Preview + 1-cue API test!)
        prev_card = tk.Frame(col, bg=p['main_panel_bg'], padx=10, pady=8,
                             highlightthickness=1, highlightbackground=p['border_secondary'])
        prev_card.pack(fill='x')
        r_ph = tk.Frame(prev_card, bg=p['main_panel_bg']); r_ph.pack(fill='x', pady=(0, 5))
        tk.Label(r_ph, text='👁  Xem thử bản dịch', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        self.sample_meta_lbl = tk.Label(r_ph, text='', bg=p['main_panel_bg'], fg=p['text_muted'],
                                        font=('Segoe UI', -9))
        self.sample_meta_lbl.pack(side='left', padx=(10, 0))
        self.btn_test_sample = tk.Button(r_ph, text='↻ Dịch thử', command=self._translate_sample_cue,
                                         bg=p['card_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
                                         bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.btn_test_sample.pack(side='right')
        tk.Button(r_ph, text='▶', command=lambda: self._step_sample(1), bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, width=2, pady=2, cursor='hand2').pack(side='right', padx=(2, 4))
        tk.Button(r_ph, text='◀', command=lambda: self._step_sample(-1), bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, width=2, pady=2, cursor='hand2').pack(side='right')

        r_g = tk.Frame(prev_card, bg=p['main_panel_bg']); r_g.pack(fill='x', pady=2)
        tk.Label(r_g, text='Gốc', width=5, bg=p['card_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -10), pady=2).pack(side='left', padx=(0, 8))
        self.lbl_sample_src = tk.Label(r_g, text='', bg=p['main_panel_bg'], fg=p['text_secondary'],
                                       font=('Segoe UI', -11), anchor='w')
        self.lbl_sample_src.pack(side='left', fill='x', expand=True)

        r_d = tk.Frame(prev_card, bg=p['main_panel_bg']); r_d.pack(fill='x', pady=2)
        tk.Label(r_d, text='Dịch', width=5, bg=p['accent_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -10), pady=2).pack(side='left', padx=(0, 8))
        self.v_sample_dst = tk.StringVar(value='')
        tk.Entry(r_d, textvariable=self.v_sample_dst, bg=p['main_panel_bg'], fg=p['text_primary'],
                 insertbackground=p['text_primary'], bd=0, font=('Segoe UI Semibold', -12)).pack(side='left', fill='x', expand=True)

    # =========================================================================
    # INTERACTIONS & LOGIC
    # =========================================================================
    def _set_speed_mode(self, mode):
        self.v_speed_mode.set(mode)
        self._style_speed_btns()

    def _style_speed_btns(self):
        p = self.tm.colors
        cur = self.v_speed_mode.get()
        for k, b in self._speed_btns.items():
            on = (k == cur)
            b.configure(
                bg=p['accent'] if on else p['card_bg'],
                fg=p['active_button_text'] if on else p['text_primary'],
            )

    def _select_category(self, cat):
        self._active_cat = cat
        self._render_style_grid()

    def _on_search_change(self, *_):
        if self._search_timer:
            self.after_cancel(self._search_timer)
        self._search_timer = self.after(100, self._render_style_grid)

    def _render_style_grid(self):
        p = self.tm.colors
        for cat, b in self._cat_btns.items():
            on = (cat == self._active_cat)
            b.configure(fg=p['accent'] if on else p['text_secondary'])
            self._cat_lines[cat].configure(bg=p['accent'] if on else p['secondary_panel_bg'])

        for w in self._g_inner.winfo_children():
            w.destroy()
        self._card_photos = []

        q = TS.strip_accents(self.v_search.get().strip())
        styles = TS.list_all_styles()
        if q:
            shown = [s for s in styles if q in TS.strip_accents(s['name']) or q in TS.strip_accents(s['category'])]
        elif self._active_cat == 'Tất cả':
            shown = styles
        else:
            shown = [s for s in styles if s['category'] == self._active_cat]

        cur_s = self.v_style.get().strip().lower()
        cols = 3
        for idx, st in enumerate(shown):
            is_sel = (st['name'].lower() == cur_s)
            ph = TS.render_style_card_photo(
                st['name'], st['palette'], st['motif'], w=184, h=96,
                selected=is_sel, accent_hex=p['accent'],
            )
            self._card_photos.append(ph)

            def _pick(nm=st['name']):
                # NEVER calls API when switching style cards! (TEST 07)
                self.v_style.set(nm)
                self._render_style_grid()

            btn = tk.Button(self._g_inner, image=ph, command=_pick, bg=p['secondary_panel_bg'],
                            activebackground=p['secondary_panel_bg'], bd=0, relief='flat', cursor='hand2')
            btn.grid(row=idx // cols, column=idx % cols, padx=4, pady=4, sticky='nsew')
        for c_i in range(cols):
            self._g_inner.columnconfigure(c_i, weight=1)

    def _create_custom_style(self):
        nm = simpledialog.askstring('Tạo phong cách dịch mới', 'Tên phong cách:', parent=self)
        if not nm or not nm.strip():
            return
        pr = simpledialog.askstring('Hướng dẫn phong cách', f'Quy tắc dịch cho "{nm.strip()}":', parent=self)
        if not pr or not pr.strip():
            return
        TS.save_custom_style(nm.strip(), pr.strip())
        self.v_style.set(nm.strip())
        self._active_cat = 'Tùy chỉnh'
        self._render_style_grid()

    def _save_inst_preset(self):
        txt = self.txt_extra.get('1.0', 'end-1c').strip()
        if not txt:
            return
        nm = simpledialog.askstring('Lưu mẫu chỉ dẫn', 'Tên mẫu chỉ dẫn:', parent=self)
        if nm and nm.strip():
            d = TS.save_instruction_preset(nm.strip(), txt)
            self.cb_inst['values'] = list(d.keys())
            self.v_inst_preset.set(nm.strip())

    def _apply_inst_preset(self, _e=None):
        d = TS.load_instruction_presets()
        val = d.get(self.v_inst_preset.get(), '')
        if val:
            self.txt_extra.delete('1.0', 'end')
            self.txt_extra.insert('1.0', val)

    def _refresh_tracks(self):
        opts = []
        self._track_map = {}
        for tk_id, label in [('S1', 'Phụ đề gốc'), ('S2', 'Phụ đề tiếng Việt'), ('T1', 'Văn bản')]:
            cnt = len(subtitles(self.ui.m, tk_id))
            disp = f'{tk_id} · {label} ({cnt} dòng)'
            opts.append(disp)
            self._track_map[disp] = tk_id
            if tk_id == self.v_src.get():
                self.v_src_disp.set(disp)
        self.cb_src['values'] = opts
        if not self.v_src_disp.get() and opts:
            self.v_src_disp.set(opts[0])
            self.v_src.set(self._track_map[opts[0]])

    def _on_track_select(self, _e=None):
        tk_id = self._track_map.get(self.v_src_disp.get(), 'S1')
        self.v_src.set(tk_id)
        self._sample_idx = 0
        self._update_scope_ui()
        self._refresh_sample_preview()

    def _update_scope_ui(self):
        tk_id = self.v_src.get()
        all_c = subtitles(self.ui.m, tk_id)
        sel_c = [c for c in all_c if c['id'] in getattr(self.ui, 'ids', set())]
        if not sel_c and self.target_clip and self.target_clip.get('k') == tk_id:
            sel_c = [self.target_clip]

        self.rb_all.configure(text=f'Toàn bộ {len(all_c)} dòng')
        self.rb_sel.configure(text=f'{len(sel_c)} dòng đang chọn', state='normal' if sel_c else 'disabled')
        self.rb_ovr.configure(text=f'Ghi đè {tk_id}')

        targets = self._TR.select_scope_cues(self.ui, tk_id, self.v_scope.get(), self.target_clip)
        if self.state == 'idle':
            self.btn_start.configure(text=f'▶  Bắt đầu dịch · {len(targets)} dòng')

    def _refresh_sample_preview(self):
        cues = subtitles(self.ui.m, self.v_src.get())
        if not cues:
            self.lbl_sample_src.configure(text='Chưa có câu phụ đề nào trong Track này.')
            self.v_sample_dst.set('')
            self.sample_meta_lbl.configure(text='')
            return
        idx = self._sample_idx % len(cues)
        c = cues[idx]
        src_txt = c.get('text', '')
        dur_ms = max(250, c['b'] - c['a'])
        cps = self._TR.compute_cps(src_txt, dur_ms)
        self.lbl_sample_src.configure(text=src_txt[:90])
        if not self.v_sample_dst.get():
            self.v_sample_dst.set(src_txt)
        self.sample_meta_lbl.configure(text=f"Câu #{idx + 1}/{len(cues)} • {dur_ms / 1000.0:.1f}s • {cps} CPS • {c.get('role', 'NV1')}")

    def _step_sample(self, delta):
        cues = subtitles(self.ui.m, self.v_src.get())
        if not cues:
            return
        self._sample_idx = (self._sample_idx + delta) % len(cues)
        self.v_sample_dst.set('')
        self._refresh_sample_preview()

    def _translate_sample_cue(self):
        """Translate ONLY the 1 preview sample cue via real API on background thread (NEVER modifies Timeline!)."""
        cues = subtitles(self.ui.m, self.v_src.get())
        if not cues or self._sample_testing:
            return
        c = cues[self._sample_idx % len(cues)]
        self._sample_testing = True
        self.btn_test_sample.configure(state='disabled', text='Đang dịch thử…')

        def _work():
            try:
                st_rule = TS.get_style_prompt(self.v_style.get())
                extra = self.txt_extra.get('1.0', 'end-1c').strip()
                res = self.ui.gemini.translate(
                    [{'cueId': c['id'], 'sourceText': c.get('text', '')}],
                    model_id=self.v_model.get(),
                    context=f'{st_rule} {extra}'.strip(),
                    style_hint=self.v_style.get(),
                    target_lang=self.v_dst_lang.get(),
                    fast_mode=True,
                )
                tr = (res.get('valid', {}).get(c['id'], {}).get('translatedText') or '').strip()
                self.ui.q.put(lambda t=tr: self._done_sample(t))
            except Exception as exc:
                self.ui.q.put(lambda e=str(exc): self._done_sample('', e))

        threading.Thread(target=_work, daemon=True).start()

    def _done_sample(self, txt, err=''):
        self._sample_testing = False
        if not self.winfo_exists():
            return
        self.btn_test_sample.configure(state='normal', text='↻ Dịch thử')
        if err:
            self.badge.configure(text='Lỗi dịch thử', fg=self.tm.colors['status_err'])
        elif txt:
            self.v_sample_dst.set(txt)
            cues = subtitles(self.ui.m, self.v_src.get())
            if cues:
                c = cues[self._sample_idx % len(cues)]
                cps = self._TR.compute_cps(txt, max(250, c['b'] - c['a']))
                self.sample_meta_lbl.configure(text=f"Câu #{(self._sample_idx % len(cues)) + 1}/{len(cues)} • {cps} CPS • {c.get('role', 'NV1')}")

    def _on_provider_change(self, init=False):
        prov = self.v_provider.get()
        p = self.tm.colors
        if prov == 'Google Gemini':
            models = [m['id'] for m in self.ui.gemini.registry.models_for_task('translation')] or ['gemini-2.5-flash', 'gemini-2.5-pro']
            self.cb_model['values'] = models
            if self.v_model.get() not in models:
                self.v_model.set(models[0])
            if self.ui.gemini.has_key:
                self.api_status_lbl.configure(text='● Đã kết nối Gemini', fg=p['status_ok'])
            else:
                self.api_status_lbl.configure(text='● Chưa có API Key', fg=p['status_warn'])
        elif prov == 'ChatGPT Account (Không cần API Key)':
            models = self.ui.chatgpt.list_available_models() or ['gpt-4.1-mini', 'gpt-4.1']
            self.cb_model['values'] = models
            if self.v_model.get() not in models:
                self.v_model.set(models[0])
            ok_cg, msg_cg = self.ui.chatgpt.can_translate()
            self.api_status_lbl.configure(text=f'● {msg_cg}', fg=p['status_ok'] if ok_cg else p['status_warn'])
        else:
            models = ['gpt-4.1-mini', 'gpt-4.1', 'gpt-4o-mini']
            self.cb_model['values'] = models
            if self.v_model.get() not in models:
                self.v_model.set(models[0])
            has_ok = bool(self.ui.keys.get('OpenAI', '').strip())
            self.api_status_lbl.configure(text='● Đã có OpenAI Key' if has_ok else '● Chưa có Key', fg=p['status_ok'] if has_ok else p['status_warn'])

    def _sync_models(self):
        if self.v_provider.get() == 'Google Gemini':
            def _w():
                try:
                    self.ui.gemini.sync_models()
                    self.ui.q.put(lambda: (self._on_provider_change(), self.badge.configure(text='Đã đồng bộ Models', fg=self.tm.colors['status_ok'])))
                except Exception as exc:
                    self.ui.q.put(lambda e=str(exc): mb.showerror('Đồng bộ Models', e, parent=self))
            threading.Thread(target=_w, daemon=True).start()
        elif self.v_provider.get() == 'ChatGPT Account (Không cần API Key)':
            chatgpt_account_dialog.open_chatgpt_account_dialog(self.ui)

    def _test_connection(self):
        if self.v_provider.get() == 'Google Gemini':
            if not self.ui.gemini.has_key:
                mb.showwarning('Google Gemini', 'Chưa cấu hình Google API Key.', parent=self)
                return
            self.badge.configure(text='Đang kiểm tra…', fg=self.tm.colors['status_info'])

            def _w():
                ok, msg = self.ui.gemini.test_connection()
                self.ui.q.put(lambda: (
                    self.badge.configure(text='✓ Kết nối OK' if ok else '✖ Lỗi kết nối',
                                         fg=self.tm.colors['status_ok'] if ok else self.tm.colors['status_err']),
                    mb.showinfo('Kiểm tra kết nối', msg, parent=self) if ok else mb.showerror('Kiểm tra kết nối', msg, parent=self),
                ))
            threading.Thread(target=_w, daemon=True).start()

    def _log(self, msg):
        self.log_txt.configure(state='normal')
        self.log_txt.insert('end', msg + '\n')
        self.log_txt.see('end')
        self.log_txt.configure(state='disabled')

    def _build_cfg(self, retry_ids=None):
        src_trk = self.v_src.get()
        all_scene = subtitles(self.ui.m, src_trk)
        if retry_ids:
            targets = [c for c in all_scene if c['id'] in retry_ids]
        else:
            targets = self._TR.select_scope_cues(self.ui, src_trk, self.v_scope.get(), self.target_clip)

        sp = self.v_speed_mode.get()
        turbo_sp = {'Nhanh': 'Siêu nhanh', 'Cân bằng': 'Cân bằng', 'Chuyên sâu': 'Chính xác cao', 'Tùy chỉnh': 'Tùy chỉnh'}.get(sp, 'Cân bằng')
        ctx_lvl = {'Nhanh': 'Ít', 'Cân bằng': 'Cân bằng', 'Chuyên sâu': 'Chuyên sâu', 'Tùy chỉnh': 'Cân bằng'}.get(sp, 'Cân bằng')
        out_mode = 'Thay thế Track nguồn bằng bản dịch' if self.v_out_mode.get() == 'overwrite' else 'Tạo Track dịch mới'
        dest_trk = src_trk if out_mode == 'Thay thế Track nguồn bằng bản dịch' else ('S2' if src_trk != 'S2' else 'S1')

        return {
            'src_track': src_trk,
            'dest_track': dest_trk,
            'output_mode': out_mode,
            'provider': self.v_provider.get(),
            'model': self.v_model.get(),
            'review_model': self.prefs.get('review_model', 'gemini-4-carbon'),
            'style': self.v_style.get(),
            'speed_mode': turbo_sp,
            'context_level': ctx_lvl,
            'src_lang': self.v_src_lang.get(),
            'dst_lang': self.v_dst_lang.get(),
            'detect_chars': bool(self.v_detect_chars.get()),
            'opt_cps': bool(self.v_opt_cps.get()),
            'max_cps': int(self.v_max_cps.get() or 19),
            'post_clean': bool(self.v_post_clean.get()),
            'ai_review': bool(self.v_ai_review.get() or sp == 'Chuyên sâu'),
            'protect_manual': bool(self.v_protect_manual.get()),
            'use_cache': bool(self.v_use_cache.get()),
            'workers': self.v_workers.get(),
            'extra_prompt': self.txt_extra.get('1.0', 'end-1c').strip(),
            'targets': targets,
            'scene': all_scene,
            '_src_text_snap': {c['id']: c.get('text', '') for c in targets},
            '_video_file_snap': self.ui.m.get('file', ''),
        }

    def _start_translation(self, retry_ids=None):
        if self.state == 'running':
            if self.runner:
                self.runner.cancel()
            return
        cfg = self._build_cfg(retry_ids=retry_ids)
        if not cfg['targets']:
            mb.showinfo('Dịch phụ đề', 'Không có câu phụ đề nào trong phạm vi đã chọn.', parent=self)
            return

        if self.v_save_def.get():
            self._TR.save_trans_prefs({
                'provider': cfg['provider'], 'model': cfg['model'], 'style': cfg['style'],
                'speed_mode': self.v_speed_mode.get(), 'src_lang': cfg['src_lang'], 'dst_lang': cfg['dst_lang'],
                'opt_cps': cfg['opt_cps'], 'max_cps': cfg['max_cps'], 'detect_chars': cfg['detect_chars'],
                'post_clean': cfg['post_clean'], 'protect_manual': cfg['protect_manual'],
                'workers': cfg['workers'], 'save_default': True,
            })

        if not self._prog_visible:
            self.prog_wrap.pack(side='bottom', fill='x')
            self._prog_visible = True
        self.log_txt.configure(state='normal'); self.log_txt.delete('1.0', 'end'); self.log_txt.configure(state='disabled')
        self.pb['value'] = 2; self.pct_lbl.configure(text='2%')
        self._set_state('running')

        self.runner = self._TR.TranslationJobRunner(
            self.ui, cfg, on_progress=self._on_progress, on_done=self._on_done, on_error=self._on_error,
        )
        self.runner.start()

    def _retry_failed_only(self):
        if self.last_report and self.last_report.get('failed_ids'):
            self._start_translation(retry_ids=set(self.last_report['failed_ids']))

    def _set_state(self, st):
        self.state = st
        p = self.tm.colors
        self.btn_retry.pack_forget()
        self.btn_edit_tl.pack_forget()
        if st == 'running':
            self.badge.configure(text='Đang dịch…', fg=p['accent'])
            self.btn_start.configure(text='■  Dừng', bg=p['status_err'])
            self.btn_close.configure(text='Thu nhỏ')
        elif st == 'done':
            self.btn_start.configure(text='▶  Dịch lại', bg=p['accent'])
            self.btn_close.configure(text='Đóng')
            if self.last_report and self.last_report.get('failed'):
                self.btn_retry.pack(side='right', padx=(0, 8))
            elif self.last_report and self.last_report.get('written', 0) > 0:
                self.btn_edit_tl.pack(side='right', padx=(0, 8))
        else:
            self.btn_start.configure(bg=p['accent'])
            self.btn_close.configure(text='Đóng')
            self._update_scope_ui()

    def _on_progress(self, step, pct, stage, log_msg, done_cnt, elapsed):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct
        self.pct_lbl.configure(text=f'{pct}%  ({elapsed:.1f}s)')
        self.stage_lbl.configure(text=stage)
        if log_msg:
            self._log(log_msg)

    def _on_done(self, rep):
        if not self.winfo_exists():
            return
        self.last_report = rep
        self.pb['value'] = 100; self.pct_lbl.configure(text=f"100% ({rep['elapsed']:.1f}s)")
        ok_all = rep['failed'] == 0
        self.badge.configure(text='✓ Hoàn tất' if ok_all else f"Hoàn tất ({rep['failed']} lỗi)",
                             fg=self.tm.colors['status_ok'] if ok_all else self.tm.colors['status_warn'])
        self.stage_lbl.configure(text=f"✓ Đã ghi {rep['written']}/{rep['requested']} câu vào Track {rep['dest_track']} ({rep['elapsed']:.1f}s)")
        self._log(f"✓ Hoàn tất: {rep['written']} thành công · {rep['failed']} lỗi · {rep['skipped_manual']} giữ sửa tay.")
        self._set_state('done')

    def _on_error(self, err):
        if not self.winfo_exists():
            return
        if err == '__CANCELLED__':
            self.badge.configure(text='Đã dừng', fg=self.tm.colors['status_warn'])
            self._log('■ Đã dừng dịch theo yêu cầu.')
        else:
            self.badge.configure(text='Lỗi dịch thuật', fg=self.tm.colors['status_err'])
            self._log('✖ Lỗi: ' + err)
        self._set_state('done')

    def _on_close(self):
        if self.runner and self.runner.running:
            self.withdraw()
            return
        self.ui.translator_win = None
        self.destroy()
