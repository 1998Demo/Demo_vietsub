"""DM Tun VN • Professional Translation Studio (5-Zone Workspace, Graphite Mint & Full Theme Sync).
- Zone A: Header (DM | Dịch phụ đề | video_name + live status dot + window controls)
- Zone B (30% Left): Cấu hình dịch (Track, Mandatory All-Track Scope, Languages, Provider/Model, Floating 56+ Style Library, 3 Speed Modes, Output, Options, Extra Instructions)
- Zone C (Top-Right 55%): Shared Video Preview Player with live Subtitle Overlay (ZERO extra decoder!)
- Zone D (Bottom-Right 45%): Side-by-Side Comparison Table (virtualized Treeview for 1,000+ rows, Filters, Search, Single-Click Direct Editor, Right-Click 1-cue AI Menu)
- Zone E (Fixed Footer): 4 dynamic states (Idle / Running / Done with Timing Details / Error) + Undo/Redo."""
from copy import deepcopy
import json
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import messagebox as mb, simpledialog, ttk
from PIL import Image, ImageDraw, ImageFont, ImageTk

import ai_runtime_core as AIR
import chatgpt_account_dialog
import smart_one_line_engine as SOL
import translation_styles as TS
from studio_core import E, subtitles

LAYOUT_PREFS_PATH = Path.home() / '.dm_editor' / 'translator_studio_layout.json'


def _fmt_tc(ms):
    ms = max(0, int(ms or 0))
    m = (ms // 60000) % 60
    s = (ms // 1000) % 60
    rem = ms % 1000
    return f'{m:02d}:{s:02d}.{rem:03d}'


class ManualTranslatorDialog(tk.Toplevel):
    """DM | Dịch phụ đề — 5-Zone Professional Translation Studio."""

    def __init__(self, ui, target_clip=None):
        import translator_studio as TR
        self._TR = TR
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['app_bg'])
        vid_name = Path(ui.m.get('file') or 'Untitled').name if ui.m.get('file') else 'Chưa mở video'
        self._vid_name = vid_name
        self.title(f'TV | Dịch phụ đề | {vid_name}')
        self.transient(ui.r)
        if hasattr(ui, 'brand'):
            ui.brand.apply_window_icon(self)
        self._theme_manager = self.tm
        self.tm.register(self, bg='app_bg')
        self.tm.track_window(self)

        # Restore or compute responsive geometry (default 1320x820, min 960x620)
        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        saved = self._load_layout()
        dw = min(saved.get('w', 1320), sw - 36)
        dh = min(saved.get('h', 820), sh - 64)
        dw, dh = max(960, dw), max(620, dh)
        x = max(8, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(8, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(960, 620)

        self.target_clip = target_clip
        self.prefs = TR.load_trans_prefs()
        self.runner = None
        self.state = 'idle'  # idle | running | done | error
        self.last_report = None
        self._style_popup = None
        self._card_photos = []
        self._prev_photo = None
        self._active_cat = 'Phim'
        self._search_timer = None
        self._tbl_search_timer = None
        self._selected_cue_id = None
        self._orig_edit_backup = {}
        self._adv_open = False
        self._left_collapsed = False
        self._single_busy = False
        self._rt = AIR.get_runtime(ui)
        self._probe_gen = 0
        self._tbl_gen = 0
        self._tbl_chunk_after = None
        self._last_table_sig = None

        # Initial source track
        t_init = 'S1'
        if target_clip and target_clip.get('k') in ('S1', 'S2', 'T1'):
            t_init = target_clip['k']
        elif not subtitles(ui.m, 'S1') and subtitles(ui.m, 'S2'):
            t_init = 'S2'

        # Core state variables (ALWAYS ALL TRACK by default — §07!)
        self.v_src = tk.StringVar(value=t_init)
        self.v_scope = tk.StringVar(value='Toàn bộ Track')
        self.v_out_mode = tk.StringVar(value='Ghi đè Track hiện tại')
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

        self.v_opt_cps = tk.BooleanVar(value=bool(self.prefs.get('opt_cps', True)))
        self.v_max_cps = tk.IntVar(value=int(self.prefs.get('max_cps', 19)))
        self.v_target_cps = tk.IntVar(value=int(self.prefs.get('target_cps', 17)))
        self.v_single_line = tk.BooleanVar(value=bool(self.prefs.get('single_line_enabled', True)))
        self.v_auto_condense = tk.BooleanVar(value=bool(self.prefs.get('auto_condense', True)))
        self.v_auto_shrink = tk.BooleanVar(value=bool(self.prefs.get('auto_shrink_font', True)))
        self.v_max_retries = tk.IntVar(value=int(self.prefs.get('max_rewrite_attempts', 2)))
        self.v_apply_scope = tk.StringVar(value=str(self.prefs.get('apply_scope', SOL.APPLY_SCOPES[0])))
        self.v_detect_chars = tk.BooleanVar(value=bool(self.prefs.get('detect_chars', True)))
        self.v_post_clean = tk.BooleanVar(value=bool(self.prefs.get('post_clean', True)))
        self.v_protect_manual = tk.BooleanVar(value=bool(self.prefs.get('protect_manual', True)))
        self.v_use_cache = tk.BooleanVar(value=bool(self.prefs.get('use_cache', True)))
        self.v_allow_fallback = tk.BooleanVar(value=bool(self.prefs.get('allow_fallback', False)))
        self.v_opt_dubbing = tk.BooleanVar(value=bool(self.prefs.get('optimize_dubbing', True)))
        self.v_ai_review = tk.BooleanVar(value=bool(self.prefs.get('ai_review', False)))
        self._resume_translated = {}
        if not hasattr(self.ui, 'char_memory') or self.ui.char_memory is None:
            import character_memory as CM
            self.ui.char_memory = CM.CharacterMemoryStore()
        w_init = str(self.prefs.get('workers', 'Auto'))
        if w_init not in ('Auto', '16', '12', '8', '4', '2', '1'):
            w_init = 'Auto'
        self.v_workers = tk.StringVar(value=w_init)
        self.v_save_def = tk.BooleanVar(value=bool(self.prefs.get('save_default', False)))
        self.v_inst_preset = tk.StringVar(value='')

        # Preview & Table state
        self.v_sub_disp = tk.StringVar(value='Chỉ bản dịch')
        self.v_tbl_filter = tk.StringVar(value='Tất cả')
        self.v_tbl_search = tk.StringVar(value='')
        self.v_edit_src = tk.StringVar(value='')
        self.v_edit_dst = tk.StringVar(value='')

        self._build_ui()
        self._refresh_tracks()
        self._on_provider_change(init=True)
        self._refresh_table()
        self._render_preview_frame()
        self._update_scope_ui()
        self._set_state('idle')

        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme_changed, owner=self)
        self.protocol('WM_DELETE_WINDOW', self._on_close)
        self.bind('<Escape>', lambda _e: self._close_style_popup() if self._style_popup else None)

    def _norm_speed(self, s):
        m = {'Siêu nhanh': 'Nhanh', 'Chính xác cao': 'Chuyên sâu', 'Kiểm duyệt': 'Chuyên sâu', 'Tùy chỉnh': 'Cân bằng'}
        s = m.get(s, s)
        return s if s in ('Nhanh', 'Cân bằng', 'Chuyên sâu') else 'Cân bằng'

    def _norm_style(self, s):
        m = {'Hội thoại tự nhiên': 'Tự nhiên', 'Phim Trung hiện đại': 'Hiện đại', 'Tiên hiệp': 'Tu tiên', 'Gia đình': 'Drama gia đình'}
        return m.get(s, s or 'Tự nhiên')

    def _load_layout(self):
        if LAYOUT_PREFS_PATH.is_file():
            try:
                return json.loads(LAYOUT_PREFS_PATH.read_text(encoding='utf-8'))
            except Exception:
                pass
        return {}

    def _save_layout(self):
        try:
            LAYOUT_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
            LAYOUT_PREFS_PATH.write_text(json.dumps({
                'w': self.winfo_width(), 'h': self.winfo_height(),
            }), encoding='utf-8')
        except Exception:
            pass

    # =========================================================================
    # 5-ZONE UI BUILDER (§02–§06, §14–§16, §23)
    # =========================================================================
    def _build_ui(self):
        p = self.tm.colors

        # ---------- ZONE A: HEADER BAR (46px) ----------
        hdr = tk.Frame(self, bg=p['title_bar_bg'], padx=16, pady=10)
        hdr.pack(fill='x')
        self._hdr = hdr
        if hasattr(self.ui, 'brand'):
            self.ui.brand.make_dialog_logo_label(hdr, p['title_bar_bg'], size=24).pack(side='left')
        else:
            tk.Label(hdr, text='TV', bg='#FF1717', fg='#FFFFFF', font=('Segoe UI Bold', -13), padx=8, pady=2).pack(side='left')
        tk.Label(hdr, text='  |  Dịch phụ đề  |  ', bg=p['title_bar_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -15)).pack(side='left')
        self.lbl_vid_name = tk.Label(hdr, text=self._vid_name, bg=p['title_bar_bg'], fg=p['text_secondary'],
                                     font=('Segoe UI', -13))
        self.lbl_vid_name.pack(side='left')

        tk.Button(hdr, text='✕', command=self._on_close, bg=p['title_bar_bg'], fg=p['text_secondary'],
                  activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                  bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -13)).pack(side='right')
        tk.Button(hdr, text='◧', command=self._toggle_left_panel, bg=p['title_bar_bg'], fg=p['text_secondary'],
                  activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                  bd=0, padx=7, pady=2, cursor='hand2', font=('Segoe UI', -12)).pack(side='right', padx=(0, 4))
        self.badge = tk.Label(hdr, text='● Sẵn sàng', bg=p['title_bar_bg'], fg=p['status_ok'],
                              font=('Segoe UI Semibold', -11), padx=10, pady=2)
        self.badge.pack(side='right', padx=(0, 8))

        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # ---------- ZONE E: FIXED BOTTOM ACTION BAR (60px) ----------
        tk.Frame(self, bg=p['divider'], height=1).pack(side='bottom', fill='x')
        foot = tk.Frame(self, bg=p['title_bar_bg'], padx=18, pady=12)
        foot.pack(side='bottom', fill='x')
        self._foot = foot

        self.foot_left = tk.Frame(foot, bg=p['title_bar_bg'])
        self.foot_left.pack(side='left', fill='x', expand=True)
        self.foot_right = tk.Frame(foot, bg=p['title_bar_bg'])
        self.foot_right.pack(side='right')

        # Slim modern progress strip above footer (shown only when running)
        self.prog_strip = tk.Frame(self, bg=p['secondary_panel_bg'], padx=18, pady=5)
        r_ps = tk.Frame(self.prog_strip, bg=p['secondary_panel_bg']); r_ps.pack(fill='x')
        self.stage_lbl = tk.Label(r_ps, text='', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                                  font=('Segoe UI Semibold', -11), anchor='w')
        self.stage_lbl.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(r_ps, text='0%', bg=p['secondary_panel_bg'], fg=p['accent'],
                                font=('Segoe UI Semibold', -11))
        self.pct_lbl.pack(side='right')
        self.pb = ttk.Progressbar(self.prog_strip, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=(3, 0))

        # ---------- MAIN SPLIT: LEFT 30% / RIGHT 70% (DRAGGABLE!) ----------
        self.h_pane = tk.PanedWindow(self, orient='horizontal', bg=p['divider'], bd=0, sashwidth=4, sashrelief='flat')
        self.h_pane.pack(fill='both', expand=True)

        # ZONE B: LEFT CONFIGURATION COLUMN
        self.left_col = tk.Frame(self.h_pane, bg=p['main_panel_bg'])
        self._build_left_column(self.left_col, p)

        # RIGHT WORKSPACE: TOP PREVIEW (55%) / BOTTOM COMPARISON TABLE (45%)
        self.v_pane = tk.PanedWindow(self.h_pane, orient='vertical', bg=p['divider'], bd=0, sashwidth=4, sashrelief='flat')
        self.preview_zone = tk.Frame(self.v_pane, bg=p['app_bg'], padx=12, pady=10)
        self.table_zone = tk.Frame(self.v_pane, bg=p['secondary_panel_bg'], padx=12, pady=8)

        self._build_preview_zone(self.preview_zone, p)
        self._build_comparison_zone(self.table_zone, p)

        self.v_pane.add(self.preview_zone, minsize=240, height=380, stretch='always')
        self.v_pane.add(self.table_zone, minsize=210, stretch='always')

        self.h_pane.add(self.left_col, minsize=300, width=370, stretch='never')
        self.h_pane.add(self.v_pane, minsize=560, stretch='always')

    # =========================================================================
    # ZONE B: LEFT CONFIGURATION COLUMN (§06–§13)
    # =========================================================================
    def _build_left_column(self, parent, p):
        cv = tk.Canvas(parent, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(parent, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        self._l_cv = cv
        col = tk.Frame(cv, bg=p['main_panel_bg'], padx=14, pady=12)
        self._l_inner = col
        wid = cv.create_window((0, 0), window=col, anchor='nw')
        col.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(wid, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

        tk.Label(col, text='⚙  Cấu hình dịch', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -15), anchor='w').pack(fill='x', pady=(0, 10))

        # 01. Track phụ đề
        r_tr = tk.Frame(col, bg=p['main_panel_bg']); r_tr.pack(fill='x', pady=(0, 8))
        tk.Label(r_tr, text='Track phụ đề', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        self.v_src_disp = tk.StringVar()
        self.cb_src = ttk.Combobox(r_tr, textvariable=self.v_src_disp, state='readonly')
        self.cb_src.pack(side='left', fill='x', expand=True)
        self.cb_src.bind('<<ComboboxSelected>>', self._on_track_select)

        # 02. Mandatory Always-All Scope Pill (§07)
        self.scope_card = tk.Frame(col, bg=p['accent_bg'], padx=10, pady=7,
                                   highlightthickness=1, highlightbackground=p['accent'])
        self.scope_card.pack(fill='x', pady=(0, 10))
        self.lbl_scope_all = tk.Label(self.scope_card, text='✓  Toàn bộ 0 dòng', bg=p['accent_bg'],
                                      fg=p['text_primary'], font=('Segoe UI Semibold', -12), anchor='w')
        self.lbl_scope_all.pack(fill='x')

        # 03. Ngôn ngữ nguồn → đích
        tk.Label(col, text='Ngôn ngữ', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11), anchor='w').pack(fill='x', pady=(0, 3))
        r_lg = tk.Frame(col, bg=p['main_panel_bg']); r_lg.pack(fill='x', pady=(0, 9))
        ttk.Combobox(r_lg, textvariable=self.v_src_lang, values=list(TS.ALL_SRC_LANGS), state='readonly', width=13).pack(side='left', fill='x', expand=True)
        tk.Label(r_lg, text=' → ', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI Bold', -11)).pack(side='left')
        ttk.Combobox(r_lg, textvariable=self.v_dst_lang, values=list(TS.ALL_DST_LANGS), state='readonly', width=12).pack(side='left', fill='x', expand=True)

        # 04 & 05. Nhà cung cấp AI + Model dịch
        r_pr = tk.Frame(col, bg=p['main_panel_bg']); r_pr.pack(fill='x', pady=(0, 5))
        tk.Label(r_pr, text='Nhà cung cấp', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        cb_prov = ttk.Combobox(r_pr, textvariable=self.v_provider, state='readonly',
                               values=['Google Gemini', 'Qwen3 Offline (Ollama Local)', 'ChatGPT Account (Không cần API Key)', 'OpenAI API'])
        cb_prov.pack(side='left', fill='x', expand=True)
        cb_prov.bind('<<ComboboxSelected>>', lambda _e: self._on_provider_change())

        r_md = tk.Frame(col, bg=p['main_panel_bg']); r_md.pack(fill='x', pady=(0, 4))
        tk.Label(r_md, text='Model dịch', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        self.cb_model = ttk.Combobox(r_md, textvariable=self.v_model, state='readonly')
        self.cb_model.pack(side='left', fill='x', expand=True, padx=(0, 4))
        tk.Button(r_md, text='↻', command=self._sync_models, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=7, pady=2, cursor='hand2', font=('Segoe UI', -11)).pack(side='left')

        self.api_status_lbl = tk.Label(col, text='', bg=p['main_panel_bg'], fg=p['status_ok'],
                                       font=('Segoe UI', -9), anchor='w')
        self.api_status_lbl.pack(fill='x', pady=(0, 3))

        # Quick model tools bar (§04, §09): Kiểm tra | Hạn mức | Nhân vật | Mặc định
        r_mt = tk.Frame(col, bg=p['main_panel_bg']); r_mt.pack(fill='x', pady=(0, 7))
        self._r_mt = r_mt
        self._btn_quota = None
        for txt, cmd in [
            ('Kiểm tra', self._test_connection),
            ('Hạn mức', self._open_quota_page),
            ('👤 Nhân vật', self._open_char_memory),
            ('Mặc định', self._reset_model_defaults),
        ]:
            b = tk.Button(r_mt, text=txt, command=cmd, bg=p['card_bg'], fg=p['text_secondary'],
                          activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                          bd=0, padx=6, pady=2, cursor='hand2', font=('Segoe UI', -9))
            b.pack(side='left', padx=(0, 4))
            if txt == 'Hạn mức':
                self._btn_quota = b
        self.cb_model.bind('<<ComboboxSelected>>', lambda _e: self._update_model_badge())

        # Dedicated AI LOCAL • OFFLINE status card (shown ONLY when Qwen3 Offline is selected §04, §11)
        self.local_card = tk.Frame(col, bg=p['secondary_panel_bg'], padx=9, pady=7,
                                   highlightthickness=1, highlightbackground=p['border_secondary'])
        tk.Label(self.local_card, text='AI LOCAL • OFFLINE (Ollama)', bg=p['secondary_panel_bg'],
                 fg=p['accent'], font=('Segoe UI Bold', -10), anchor='w').pack(fill='x')
        self.local_info_lbl = tk.Label(self.local_card, text='Turbo Local · Lô động 20–25 câu · 1 inference tuần tự · Không cần API Key',
                                       bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                                       font=('Segoe UI', -9), justify='left', anchor='w')
        self.local_info_lbl.pack(fill='x', pady=(2, 5))
        r_lb = tk.Frame(self.local_card, bg=p['secondary_panel_bg']); r_lb.pack(fill='x')
        tk.Button(r_lb, text='Kiểm tra', command=lambda: self._on_provider_change(),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=7, pady=2, cursor='hand2',
                  font=('Segoe UI', -9)).pack(side='left', padx=(0, 4))
        tk.Button(r_lb, text='Quản lý model', command=self._open_ollama_manager,
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=8, pady=2, cursor='hand2',
                  font=('Segoe UI Semibold', -9)).pack(side='left', padx=(0, 4))
        tk.Button(r_lb, text='Khởi động', command=self._start_ollama_bg,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=7, pady=2, cursor='hand2',
                  font=('Segoe UI', -9)).pack(side='left', padx=(0, 4))
        def _clr_qcache():
            import qwen_local as _QL
            _QL.clear_qwen_cache()
            self.local_info_lbl.configure(text='✓ Đã xóa cache dịch Qwen3 (RAM + Disk).')
        tk.Button(r_lb, text='Xóa cache', command=_clr_qcache,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=7, pady=2, cursor='hand2',
                  font=('Segoe UI', -9)).pack(side='left')

        # 06. Phong cách dịch (Floating 3-column Visual Library!)
        r_st = tk.Frame(col, bg=p['main_panel_bg']); r_st.pack(fill='x', pady=(0, 8))
        tk.Label(r_st, text='Phong cách', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        self.btn_style = tk.Button(
            r_st, textvariable=self.v_style, command=self._toggle_style_popup, anchor='w',
            bg=p['input_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
            bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
            padx=8, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11),
        )
        self.btn_style.pack(side='left', fill='x', expand=True)
        tk.Label(self.btn_style, text='▾', bg=p['input_bg'], fg=p['text_secondary']).place(relx=1.0, rely=0.5, anchor='e', x=-6)

        # 07. Chế độ hiệu suất: [ Nhanh ] [ Cân bằng ] [ Chuyên sâu ] + 16 Luồng
        r_sp = tk.Frame(col, bg=p['main_panel_bg']); r_sp.pack(fill='x', pady=(0, 8))
        tk.Label(r_sp, text='Hiệu suất', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        sp_seg = tk.Frame(r_sp, bg=p['main_panel_bg']); sp_seg.pack(side='left', fill='x', expand=True)
        self._speed_btns = {}
        for sk in ('Nhanh', 'Cân bằng', 'Chuyên sâu'):
            b = tk.Button(sp_seg, text=sk, command=lambda k0=sk: self._set_speed_mode(k0),
                          bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10))
            b.pack(side='left', fill='x', expand=True, padx=1)
            self._speed_btns[sk] = b
        self._style_speed_btns()

        r_wk = tk.Frame(col, bg=p['main_panel_bg']); r_wk.pack(fill='x', pady=(0, 8))
        self._r_wk = r_wk
        tk.Label(r_wk, text='Luồng dịch', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        ttk.Combobox(r_wk, textvariable=self.v_workers, values=['16', '12', '8', '4', '2', '1', 'Auto'],
                     state='readonly', width=6).pack(side='left')
        tk.Label(r_wk, text='  ⚡ Đa luồng HTTP/2 cấp tốc', bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -10)).pack(side='left')

        # 08. Đầu ra
        r_out = tk.Frame(col, bg=p['main_panel_bg']); r_out.pack(fill='x', pady=(0, 10))
        tk.Label(r_out, text='Đầu ra', width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        self.cb_out = ttk.Combobox(r_out, textvariable=self.v_out_mode, state='readonly',
                                   values=['Ghi đè Track hiện tại', 'Tạo track mới (Song ngữ)'])
        self.cb_out.pack(side='left', fill='x', expand=True)

        # 09. Smart One Line — Các tùy chọn thông minh (§01, §12)
        sol_card = tk.Frame(col, bg=p['secondary_panel_bg'], padx=8, pady=6,
                            highlightthickness=1, highlightbackground=p['border_secondary'])
        sol_card.pack(fill='x', pady=(0, 8))
        tk.Checkbutton(
            sol_card, text='Một dòng thông minh (Smart One Line)', variable=self.v_single_line,
            bg=p['secondary_panel_bg'], fg=p['accent'], selectcolor=p['accent'],
            activebackground=p['secondary_panel_bg'], font=('Segoe UI Semibold', -10), anchor='w',
        ).pack(fill='x')
        r_opt1 = tk.Frame(sol_card, bg=p['secondary_panel_bg']); r_opt1.pack(fill='x', pady=(2, 0))
        for var, txt in [
            (self.v_auto_condense, 'Rút gọn giữ nghĩa'),
            (self.v_opt_cps, 'Khớp thời lượng'),
        ]:
            tk.Checkbutton(r_opt1, text=txt, variable=var, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                           selectcolor=p['accent'], activebackground=p['secondary_panel_bg'],
                           font=('Segoe UI', -10)).pack(side='left', padx=(0, 8))
        r_opt2 = tk.Frame(sol_card, bg=p['secondary_panel_bg']); r_opt2.pack(fill='x', pady=(1, 0))
        for var, txt in [
            (self.v_detect_chars, 'Đồng bộ xưng hô'),
            (self.v_post_clean, 'Kiểm tra câu dài'),
        ]:
            tk.Checkbutton(r_opt2, text=txt, variable=var, bg=p['secondary_panel_bg'], fg=p['text_primary'],
                           selectcolor=p['accent'], activebackground=p['secondary_panel_bg'],
                           font=('Segoe UI', -10)).pack(side='left', padx=(0, 8))

        # 10. Chỉ dẫn bổ sung
        r_ih = tk.Frame(col, bg=p['main_panel_bg']); r_ih.pack(fill='x', pady=(0, 3))
        tk.Label(r_ih, text='Chỉ dẫn bổ sung', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        tk.Button(r_ih, text='+ Lưu mẫu', command=self._save_inst_preset, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=6, pady=1, cursor='hand2', font=('Segoe UI', -9)).pack(side='right')
        self.cb_inst = ttk.Combobox(r_ih, textvariable=self.v_inst_preset, state='readonly', width=15,
                                    values=list(TS.load_instruction_presets().keys()))
        self.cb_inst.pack(side='right', padx=(0, 4))
        self.cb_inst.bind('<<ComboboxSelected>>', self._apply_inst_preset)

        self.txt_extra = tk.Text(col, height=3, bg=p['input_bg'], fg=p['text_primary'],
                                 insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                                 highlightbackground=p['border_primary'], padx=8, pady=6, wrap='word',
                                 font=('Segoe UI', -11))
        self.txt_extra.pack(fill='x', pady=(0, 8))
        init_ctx = (self.ui.m.get('context') or '').strip()
        self.txt_extra.insert('1.0', init_ctx or 'Xưng hô anh – em, giữ nguyên tên riêng.')

        # 11. Collapsible Cấu hình nâng cao
        self.btn_adv = tk.Button(col, text='▸  Cấu hình nâng cao', command=self._toggle_adv, anchor='w',
                                 bg=p['card_bg'], fg=p['text_secondary'], bd=0, padx=8, pady=5,
                                 cursor='hand2', font=('Segoe UI Semibold', -10))
        self.btn_adv.pack(fill='x')
        self.adv_box = tk.Frame(col, bg=p['secondary_panel_bg'], padx=8, pady=6)
        tk.Checkbutton(self.adv_box, text='Bảo vệ câu đã sửa thủ công', variable=self.v_protect_manual,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')
        tk.Checkbutton(self.adv_box, text='Sử dụng bộ nhớ đệm (Cache)', variable=self.v_use_cache,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')
        tk.Checkbutton(self.adv_box, text='Tối ưu lời thoại lồng tiếng (TTS)', variable=self.v_opt_dubbing,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')
        tk.Checkbutton(self.adv_box, text='Tự chuyển model dự phòng khi gặp lỗi', variable=self.v_allow_fallback,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')
        tk.Checkbutton(self.adv_box, text='Kiểm duyệt chuyên sâu lần hai (AI Review)', variable=self.v_ai_review,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI', -10)).pack(anchor='w')
        r_cw = tk.Frame(self.adv_box, bg=p['secondary_panel_bg']); r_cw.pack(fill='x', pady=(4, 0))
        tk.Label(r_cw, text='CPS mục tiêu:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9)).pack(side='left')
        tk.Spinbox(r_cw, from_=12, to=24, textvariable=self.v_target_cps, width=3, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=(2, 6))
        tk.Label(r_cw, text='Cảnh báo:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9)).pack(side='left')
        tk.Spinbox(r_cw, from_=14, to=28, textvariable=self.v_max_cps, width=3, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=(2, 6))
        tk.Label(r_cw, text='Thử lại:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9)).pack(side='left')
        tk.Spinbox(r_cw, from_=1, to=3, textvariable=self.v_max_retries, width=2, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=(2, 0))
        tk.Checkbutton(self.adv_box, text='Giảm cỡ chữ tự động tối đa 10% khi vượt khung', variable=self.v_auto_shrink,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI', -9)).pack(anchor='w', pady=(2, 0))
        r_sc_ol = tk.Frame(self.adv_box, bg=p['secondary_panel_bg']); r_sc_ol.pack(fill='x', pady=(4, 0))
        tk.Label(r_sc_ol, text='Phạm vi áp dụng:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9)).pack(side='left')
        ttk.Combobox(r_sc_ol, textvariable=self.v_apply_scope, values=list(SOL.APPLY_SCOPES), state='readonly', width=22).pack(side='right', fill='x', expand=True, padx=(4, 0))

        import translation_repair_engine as _TRE
        r_rm = tk.Frame(self.adv_box, bg=p['secondary_panel_bg']); r_rm.pack(fill='x', pady=(6, 0))
        tk.Label(r_rm, text='Model sửa:', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        cur_rm = self.ui.trans_repair.cfg.get('repair_model_mode', 'Tự động') if hasattr(self.ui, 'trans_repair') else 'Tự động'
        self.v_repair_mode = tk.StringVar(value=cur_rm)
        cb_rm = ttk.Combobox(r_rm, textvariable=self.v_repair_mode, values=list(_TRE.REPAIR_MODEL_MODES), state='readonly', width=24)
        cb_rm.pack(side='right', fill='x', expand=True, padx=(6, 0))
        cb_rm.bind('<<ComboboxSelected>>', lambda _e: self.ui.trans_repair.cfg.__setitem__('repair_model_mode', self.v_repair_mode.get()) if hasattr(self.ui, 'trans_repair') else None)

    # =========================================================================
    # ZONE C: TOP-RIGHT VIDEO PREVIEW PLAYER (§14 — SHARED FRAME PROVIDER!)
    # =========================================================================
    def _build_preview_zone(self, parent, p):
        self.prev_cv = tk.Canvas(parent, bg='#0A0C0E', highlightthickness=1, highlightbackground=p['border_secondary'])
        self.prev_cv.pack(fill='both', expand=True)
        self.prev_cv.bind('<Configure>', lambda _e: self._render_preview_frame())

        bar = tk.Frame(parent, bg=p['app_bg'], pady=6)
        bar.pack(fill='x')
        self._prev_bar = bar

        self.btn_play = tk.Button(bar, text='▶', command=self._toggle_play, bg=p['card_bg'], fg=p['text_primary'],
                                  bd=0, width=3, pady=3, cursor='hand2', font=('Segoe UI', -11))
        self.btn_play.pack(side='left', padx=(0, 4))
        tk.Button(bar, text='⏮', command=lambda: self._step_row(-1), bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, width=3, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 2))
        tk.Button(bar, text='⏭', command=lambda: self._step_row(1), bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, width=3, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 8))

        self.lbl_tc_cur = tk.Label(bar, text='00:00.000', bg=p['app_bg'], fg=p['accent'], font=('Consolas', -12))
        self.lbl_tc_cur.pack(side='left', padx=(0, 8))

        self.v_scrub = tk.DoubleVar(value=0.0)
        self.sc_scrub = ttk.Scale(bar, from_=0, to=max(1000, int(self.ui.m.get('dur', 10000))),
                                  variable=self.v_scrub, orient='horizontal', command=self._on_scrub)
        self.sc_scrub.pack(side='left', fill='x', expand=True, padx=(0, 8))

        self.lbl_tc_tot = tk.Label(bar, text=_fmt_tc(self.ui.m.get('dur', 0)), bg=p['app_bg'],
                                   fg=p['text_secondary'], font=('Consolas', -12))
        self.lbl_tc_tot.pack(side='left', padx=(0, 8))

        cb_disp = ttk.Combobox(bar, textvariable=self.v_sub_disp, state='readonly', width=12,
                               values=['Chỉ bản dịch', 'Chỉ bản gốc', 'Song ngữ', 'Ẩn phụ đề'])
        cb_disp.pack(side='right')
        cb_disp.bind('<<ComboboxSelected>>', lambda _e: self._render_preview_frame())

    # =========================================================================
    # ZONE D: BOTTOM-RIGHT COMPARISON TABLE + DIRECT SINGLE-CLICK EDITOR (§15–§17)
    # =========================================================================
    def _build_comparison_zone(self, parent, p):
        # Toolbar: Đối chiếu phụ đề | 42/42 | 0 lỗi | Filter | Search
        tb = tk.Frame(parent, bg=p['secondary_panel_bg'])
        tb.pack(fill='x', pady=(0, 6))
        self._tbl_tb = tb
        tk.Label(tb, text='Đối chiếu phụ đề', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(side='left')
        self.lbl_tbl_stats = tk.Label(tb, text='✓ 0/0  |  0 lỗi', bg=p['secondary_panel_bg'], fg=p['status_ok'],
                                      font=('Segoe UI Semibold', -11))
        self.lbl_tbl_stats.pack(side='left', padx=(12, 0))

        # Search entry (debounced; NEVER shrinks 'Dịch toàn bộ' scope!)
        s_box = tk.Frame(tb, bg=p['input_bg'], highlightthickness=1, highlightbackground=p['border_primary'])
        s_box.pack(side='right')
        tk.Label(s_box, text='🔍', bg=p['input_bg'], fg=p['text_muted'], padx=5).pack(side='left')
        tk.Entry(s_box, textvariable=self.v_tbl_search, width=16, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -10)).pack(side='left', ipady=3, padx=(0, 5))
        self.v_tbl_search.trace_add('write', self._on_tbl_search)

        cb_flt = ttk.Combobox(tb, textvariable=self.v_tbl_filter, state='readonly', width=13,
                              values=['Tất cả', 'Chưa dịch', 'Đã dịch', 'Câu lỗi', 'Vượt CPS', 'Đã sửa tay'])
        cb_flt.pack(side='right', padx=(0, 8))
        cb_flt.bind('<<ComboboxSelected>>', lambda _e: self._refresh_table())

        # Virtualized Treeview (fast with 1,000+ rows, styled 100% to active Theme!)
        tv_wrap = tk.Frame(parent, bg=p['secondary_panel_bg'])
        tv_wrap.pack(fill='both', expand=True)
        self._apply_treeview_style()
        cols = ('tc', 'src', 'dst', 'cps', 'st')
        self.tv = ttk.Treeview(tv_wrap, columns=cols, show='headings', selectmode='browse', style='DMSub.Treeview')
        self.tv.heading('tc', text='Thời gian')
        self.tv.heading('src', text='Bản gốc')
        self.tv.heading('dst', text='Bản dịch')
        self.tv.heading('cps', text='CPS')
        self.tv.heading('st', text='TT')
        self.tv.column('tc', width=92, minwidth=78, stretch=False, anchor='center')
        self.tv.column('src', width=260, minwidth=140, stretch=True)
        self.tv.column('dst', width=310, minwidth=160, stretch=True)
        self.tv.column('cps', width=54, minwidth=46, stretch=False, anchor='center')
        self.tv.column('st', width=38, minwidth=34, stretch=False, anchor='center')

        tv_sb = ttk.Scrollbar(tv_wrap, orient='vertical', command=self.tv.yview)
        self.tv.configure(yscrollcommand=tv_sb.set)
        tv_sb.pack(side='right', fill='y')
        self.tv.pack(side='left', fill='both', expand=True)
        self.tv.bind('<<TreeviewSelect>>', self._on_row_select)
        self.tv.bind('<Button-3>', self._on_row_right_click)

        # Direct Single-Click Unlocked Editor Bar (§16 — NO double-click needed!)
        ed = tk.Frame(parent, bg=p['main_panel_bg'], padx=8, pady=6,
                      highlightthickness=1, highlightbackground=p['border_primary'])
        ed.pack(fill='x', pady=(6, 0))
        self._ed_bar = ed
        tk.Label(ed, text='Gốc:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        self.ent_src = tk.Entry(ed, textvariable=self.v_edit_src, width=26, bg=p['input_bg'], fg=p['text_secondary'],
                                insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -11))
        self.ent_src.pack(side='left', fill='x', expand=True, padx=(4, 10), ipady=4)
        tk.Label(ed, text='Dịch:', bg=p['main_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10)).pack(side='left')
        self.ent_dst = tk.Entry(ed, textvariable=self.v_edit_dst, width=34, bg=p['input_bg'], fg=p['text_primary'],
                                insertbackground=p['text_primary'], bd=0, font=('Segoe UI Semibold', -12))
        self.ent_dst.pack(side='left', fill='x', expand=True, padx=(4, 6), ipady=4)

        self.ent_dst.bind('<KeyRelease>', self._on_direct_edit_live)
        self.ent_src.bind('<KeyRelease>', self._on_direct_edit_src_live)
        self.ent_dst.bind('<Return>', lambda _e: self._step_row(1))
        self.ent_dst.bind('<Escape>', self._cancel_direct_edit)

        for bt_txt, bt_cmd, is_acc in (
            ('Áp dụng toàn bộ', self._apply_one_line_scope, False),
            ('Khôi phục', self._restore_selected_translation, False),
            ('Tối ưu tất cả', self._condense_all_long_cues, False),
            ('Rút gọn câu này', self._condense_selected_cue, False),
            ('↻ Dịch lại câu này', lambda: self._retranslate_single_cue(), True),
        ):
            tk.Button(
                ed, text=bt_txt, command=bt_cmd,
                bg=p['card_bg'], fg=(p['accent'] if is_acc else p['text_primary']),
                bd=0, highlightthickness=1, highlightbackground=p['border_secondary'],
                padx=7, pady=4, cursor='hand2', font=('Segoe UI Semibold', -9),
            ).pack(side='right', padx=(3, 0))

    # =========================================================================
    # PREVIEW RENDERING & TABLE SYNC (ZERO EXTRA DECODER!)
    # =========================================================================
    def _render_preview_frame(self):
        cv = self.prev_cv
        cw = max(120, cv.winfo_width())
        ch = max(100, cv.winfo_height())
        cv.delete('all')

        # Reuse Studio's cached video frame (ZERO new decoder!)
        lf = getattr(self.ui, '_last_frame', None)
        if lf and lf[0]:
            try:
                data, dw, dh, _t = lf
                im = Image.frombytes('RGB', (int(dw), int(dh)), data)
                scale = min(cw / max(1, dw), ch / max(1, dh))
                nw, nh = max(2, int(dw * scale)), max(2, int(dh * scale))
                im = im.resize((nw, nh), Image.Resampling.BILINEAR)
                self._prev_photo = ImageTk.PhotoImage(im)
                cv.create_image(cw // 2, ch // 2, image=self._prev_photo, anchor='center')
            except Exception:
                pass
        else:
            cv.create_text(cw // 2, ch // 2 - 14, text=self._vid_name, fill='#727B85', font=('Segoe UI Semibold', -13))

        # Overlay active cue subtitle cleanly
        mode = self.v_sub_disp.get()
        if mode != 'Ẩn phụ đề':
            c = self._get_selected_cue()
            if c is not None:
                orig_t = (c.get('orig_text') or c.get('text') or '').strip()
                cur_t = (c.get('text') or '').strip()
                if mode == 'Chỉ bản gốc':
                    disp = orig_t
                elif mode == 'Song ngữ' and orig_t and orig_t != cur_t:
                    disp = f'{orig_t}\n{cur_t}'
                else:
                    disp = cur_t
                if disp:
                    y_pos = ch - 30
                    cv.create_text(cw // 2 + 1, y_pos + 1, text=disp, fill='#000000',
                                   font=('Segoe UI Bold', -16), justify='center', width=cw - 40)
                    cv.create_text(cw // 2, y_pos, text=disp, fill='#FFFFFF',
                                   font=('Segoe UI Bold', -16), justify='center', width=cw - 40)

    def _get_selected_cue(self):
        cues = subtitles(self.ui.m, self.v_src.get())
        if not cues:
            return None
        if self._selected_cue_id:
            found = next((x for x in cues if x['id'] == self._selected_cue_id), None)
            if found:
                return found
        return cues[0]

    def _on_tbl_search(self, *_):
        if self._tbl_search_timer:
            self.after_cancel(self._tbl_search_timer)
        self._tbl_search_timer = self.after(100, self._refresh_table)

    def _refresh_table(self, force=True):
        if getattr(self, '_tbl_chunk_after', None):
            try:
                self.after_cancel(self._tbl_chunk_after)
            except Exception:
                pass
            self._tbl_chunk_after = None
        cues = subtitles(self.ui.m, self.v_src.get())
        flt = self.v_tbl_filter.get()
        q_raw = self.v_tbl_search.get().strip()
        q = TS.strip_accents(q_raw)
        max_cps = int(self.v_max_cps.get() or 19)
        sig = (
            self.v_src.get(), flt, q_raw, max_cps, self.state, len(cues),
            cues[0]['id'] if cues else '', cues[-1]['id'] if cues else '',
            cues[0].get('text', '')[:20] if cues else '',
            cues[-1].get('text', '')[:20] if cues else '',
        )
        if not force and sig == self._last_table_sig and len(self.tv.get_children()) == len(cues):
            return
        self._last_table_sig = sig

        self.tv.delete(*self.tv.get_children())
        src_k = self.v_src.get()
        is_running = (self.state == 'running')
        done_cnt = 0
        err_cnt = 0
        rows_to_add = []
        for c in cues:
            orig = (c.get('orig_text') or c.get('text') or '').strip()
            dst = (c.get('text') or '').strip()
            is_translated = bool(c.get('orig_text') and dst and dst != orig) or (src_k == 'S2' and bool(dst))
            cps = self._TR.compute_cps(dst, max(250, c['b'] - c['a']))
            has_err = bool(c.get('stt_status') == 'review' or not dst)
            if is_translated:
                done_cnt += 1
            if has_err:
                err_cnt += 1

            # Filter logic (view-only — NEVER changes 'Dịch toàn bộ N dòng' scope!)
            if flt == 'Chưa dịch' and is_translated:
                continue
            if flt == 'Đã dịch' and not is_translated:
                continue
            if flt == 'Câu lỗi' and not has_err:
                continue
            if flt == 'Vượt CPS' and cps <= max_cps:
                continue
            if flt == 'Đã sửa tay' and not c.get('manual'):
                continue
            if q and q not in TS.strip_accents(orig) and q not in TS.strip_accents(dst):
                continue

            disp_dst = dst[:80] if is_translated else ('Đang xử lý...' if is_running else 'Chờ dịch...')
            disp_cps = f'{cps:.1f}' if is_translated else '—'
            st_ic = '⚠' if has_err else ('✓' if is_translated else ('…' if is_running else 'Chờ'))
            rows_to_add.append((c['id'], (_fmt_tc(c['a']), orig[:70], disp_dst, disp_cps, st_ic)))

        for cid, vals in rows_to_add:
            self.tv.insert('', 'end', iid=cid, values=vals)

        self.lbl_tbl_stats.configure(
            text=f'✓ {done_cnt}/{len(cues)}  |  {err_cnt} lỗi',
            fg=self.tm.colors['status_ok'] if err_cnt == 0 else self.tm.colors['status_warn'],
        )
        if cues and (not self._selected_cue_id or not self.tv.exists(self._selected_cue_id)):
            first_id = self.tv.get_children()[0] if self.tv.get_children() else None
            if first_id:
                self.tv.selection_set(first_id)
                self._selected_cue_id = first_id
                self._sync_editor_from_row(first_id)

    def _on_row_select(self, _e=None):
        sel = self.tv.selection()
        if not sel:
            return
        cid = sel[0]
        self._selected_cue_id = cid
        self._sync_editor_from_row(cid)
        c = self._get_selected_cue()
        if c:
            self.ui.at = c['a']
            self.v_scrub.set(c['a'])
            self.lbl_tc_cur.configure(text=_fmt_tc(c['a']))
            self._render_preview_frame()

    def _sync_editor_from_row(self, cid):
        c = next((x for x in subtitles(self.ui.m, self.v_src.get()) if x['id'] == cid), None)
        if not c:
            return
        self._orig_edit_backup[cid] = c.get('text', '')
        self.v_edit_src.set(c.get('orig_text') or c.get('text') or '')
        self.v_edit_dst.set(c.get('text', ''))

    def _on_direct_edit_live(self, _e=None):
        c = self._get_selected_cue()
        if not c:
            return
        new_txt = self.v_edit_dst.get()
        if new_txt != c.get('text'):
            c['text'] = new_txt
            c['manual'] = True
            c['dub'] = ''  # Mark TTS obsolete without auto-regenerating (§21)
            cps = self._TR.compute_cps(new_txt, max(250, c['b'] - c['a']))
            if self.tv.exists(c['id']):
                vals = list(self.tv.item(c['id'], 'values'))
                vals[2] = new_txt[:80]
                vals[3] = f'{cps:.1f}'
                self.tv.item(c['id'], values=vals)
            # Instant <5ms Preview update (ZERO video reload!)
            self._render_preview_frame()
            if hasattr(self.ui, '_update_tl_clip_label_inplace'):
                self.ui._update_tl_clip_label_inplace(c)

    def _on_direct_edit_src_live(self, _e=None):
        c = self._get_selected_cue()
        if not c:
            return
        c['orig_text'] = self.v_edit_src.get()
        if self.tv.exists(c['id']):
            vals = list(self.tv.item(c['id'], 'values'))
            vals[1] = c['orig_text'][:70]
            self.tv.item(c['id'], values=vals)

    def _cancel_direct_edit(self, _e=None):
        c = self._get_selected_cue()
        if c and c['id'] in self._orig_edit_backup:
            self.v_edit_dst.set(self._orig_edit_backup[c['id']])
            self._on_direct_edit_live()

    def _step_row(self, delta):
        children = self.tv.get_children()
        if not children:
            return
        cur = self._selected_cue_id if self._selected_cue_id in children else children[0]
        ni = max(0, min(len(children) - 1, children.index(cur) + delta))
        nid = children[ni]
        self.tv.selection_set(nid)
        self.tv.see(nid)
        self._on_row_select()

    def _toggle_play(self):
        self.ui.toggle()
        self.btn_play.configure(text='⏸' if self.ui.playing else '▶')

    def _on_scrub(self, val):
        t = int(round(float(val)))
        self.ui.at = t
        self.lbl_tc_cur.configure(text=_fmt_tc(t))

    # =========================================================================
    # RIGHT-CLICK ROW CONTEXT MENU (§17 — 1-CUE TARGETED AI ACTIONS!)
    # =========================================================================
    def _on_row_right_click(self, e):
        iid = self.tv.identify_row(e.y)
        if not iid:
            return
        self.tv.selection_set(iid)
        self._on_row_select()
        c = self._get_selected_cue()
        if not c:
            return
        p = self.tm.colors
        m = tk.Menu(self, tearoff=0, bg=p['modal_bg'], fg=p['text_primary'],
                    activebackground=p['accent'], activeforeground=p['active_button_text'])
        m.add_command(label='▶  Phát câu này', command=lambda: (setattr(self.ui, 'at', c['a']), self.ui.play() if not self.ui.playing else None))
        m.add_separator()
        m.add_command(label='↻  Dịch lại câu này', command=lambda: self._retranslate_single_cue(''))
        m.add_command(label='✨ Viết lại tự nhiên hơn', command=lambda: self._retranslate_single_cue('Viết lại lời thoại tiếng Việt thật tự nhiên, đời thường hơn.'))
        m.add_command(label='✂  Rút gọn bản dịch (tối ưu CPS)', command=lambda: self._retranslate_single_cue('Rút gọn câu dịch thật súc tích để đọc nhanh kịp lời thoại, giữ nguyên ý chính.'))
        m.add_separator()
        m.add_command(label='↩  Khôi phục bản trước', command=self._cancel_direct_edit)
        m.add_command(label='📋 Sao chép bản gốc', command=lambda: (self.clipboard_clear(), self.clipboard_append(c.get('orig_text') or c.get('text') or '')))
        m.add_command(label='📋 Sao chép bản dịch', command=lambda: (self.clipboard_clear(), self.clipboard_append(c.get('text', ''))))
        m.add_command(label='⚠  Đánh dấu cần kiểm tra', command=lambda: (c.update(stt_status='review'), self._refresh_table()))
        m.add_command(label='→  Chuyển đến Timeline', command=lambda: (setattr(self.ui, 'at', c['a']), self.ui.choose(c, False, False), self._on_close()))
        m.tk_popup(e.x_root, e.y_root)

    def _retranslate_single_cue(self, custom_hint=''):
        """Translate ONLY the 1 selected cue via real API (NEVER translates whole track!)."""
        c = self._get_selected_cue()
        if not c or self._single_busy:
            return
        self._single_busy = True
        self.badge.configure(text='● Đang dịch lại 1 câu…', fg=self.tm.colors['accent'])

        def _w():
            try:
                st_rule = TS.get_style_prompt(self.v_style.get())
                extra = self.txt_extra.get('1.0', 'end-1c').strip()
                src_text = c.get('orig_text') or c.get('text') or ''
                res = self.ui.gemini.translate(
                    [{'cueId': c['id'], 'sourceText': src_text}],
                    model_id=self.v_model.get(),
                    context=f'{st_rule} {custom_hint} {extra}'.strip(),
                    style_hint=self.v_style.get(),
                    target_lang=self.v_dst_lang.get(),
                    fast_mode=True,
                )
                tr = (res.get('valid', {}).get(c['id'], {}).get('translatedText') or '').strip()
                self.ui.q.put(lambda t=tr: self._finish_single(c, t))
            except Exception as exc:
                self.ui.q.put(lambda e=str(exc): self._finish_single(c, '', e))

        threading.Thread(target=_w, daemon=True).start()

    def _finish_single(self, c, tr, err=''):
        self._single_busy = False
        if not self.winfo_exists():
            return
        if err:
            self.badge.configure(text='● Lỗi dịch 1 câu', fg=self.tm.colors['status_err'])
            mb.showerror('Dịch lại câu này', err, parent=self)
            return
        if tr:
            self.ui.mark(('retrans_1', c['id']))
            c['orig_text'] = c.get('orig_text', c.get('text', ''))
            c['text'] = tr
            c['stt_status'] = 'ok'
            self.v_edit_dst.set(tr)
            self._refresh_table()
            self._render_preview_frame()
            self.badge.configure(text='● Đã cập nhật 1 câu', fg=self.tm.colors['status_ok'])

    # =========================================================================
    # FLOATING 56+ VISUAL STYLE LIBRARY POPUP (§10)
    # =========================================================================
    def _close_style_popup(self):
        if self._style_popup is not None:
            try:
                self._style_popup.destroy()
            except Exception:
                pass
            self._style_popup = None

    def _toggle_style_popup(self):
        if self._style_popup is not None:
            self._close_style_popup()
            return
        p = self.tm.colors
        pop = tk.Toplevel(self, bg=p['modal_bg'])
        pop.overrideredirect(True)
        pop.attributes('-topmost', True)
        self._style_popup = pop

        pw, ph = 600, 380
        bx = min(self.winfo_screenwidth() - pw - 16, self.btn_style.winfo_rootx())
        by = min(self.winfo_screenheight() - ph - 24, self.btn_style.winfo_rooty() + self.btn_style.winfo_height() + 4)
        pop.geometry(f'{pw}x{ph}+{max(12, bx)}+{max(12, by)}')

        fr = tk.Frame(pop, bg=p['secondary_panel_bg'], padx=10, pady=10,
                      highlightthickness=1, highlightbackground=p['accent'])
        fr.pack(fill='both', expand=True)

        # Search + Close
        top = tk.Frame(fr, bg=p['secondary_panel_bg']); top.pack(fill='x', pady=(0, 6))
        v_sq = tk.StringVar()
        tk.Entry(top, textvariable=v_sq, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -11)).pack(side='left', fill='x', expand=True, ipady=4, padx=(0, 6))
        tk.Button(top, text='+ Tạo', command=self._create_custom_style, bg=p['card_bg'], fg=p['accent'],
                  bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 4))
        tk.Button(top, text='✕', command=self._close_style_popup, bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, padx=7, pady=3, cursor='hand2').pack(side='right')

        # Category tabs
        cats = tk.Frame(fr, bg=p['secondary_panel_bg']); cats.pack(fill='x', pady=(0, 6))
        g_cv = tk.Canvas(fr, bg=p['secondary_panel_bg'], highlightthickness=0, bd=0)
        g_sb = ttk.Scrollbar(fr, orient='vertical', command=g_cv.yview)
        g_cv.configure(yscrollcommand=g_sb.set)
        g_sb.pack(side='right', fill='y')
        g_cv.pack(side='left', fill='both', expand=True)
        g_in = tk.Frame(g_cv, bg=p['secondary_panel_bg'])
        g_w = g_cv.create_window((0, 0), window=g_in, anchor='nw')
        g_in.bind('<Configure>', lambda _e: g_cv.configure(scrollregion=g_cv.bbox('all')))
        g_cv.bind('<Configure>', lambda e: g_cv.itemconfigure(g_w, width=e.width))

        def _fill():
            for w in g_in.winfo_children():
                w.destroy()
            pop._photos = []
            q = TS.strip_accents(v_sq.get().strip())
            all_st = TS.list_all_styles()
            if q:
                shown = [s for s in all_st if q in TS.strip_accents(s['name']) or q in TS.strip_accents(s['category'])]
            elif self._active_cat == 'Tất cả':
                shown = all_st
            else:
                shown = [s for s in all_st if s['category'] == self._active_cat]
            cur_l = self.v_style.get().strip().lower()
            for idx, st in enumerate(shown):
                ph_i = TS.render_style_card_photo(
                    st['name'], st['palette'], st['motif'], w=178, h=86,
                    selected=(st['name'].lower() == cur_l), accent_hex=p['accent'],
                )
                pop._photos.append(ph_i)
                tk.Button(
                    g_in, image=ph_i,
                    command=lambda nm=st['name']: (self.v_style.set(nm), self._close_style_popup()),
                    bg=p['secondary_panel_bg'], bd=0, relief='flat', cursor='hand2',
                ).grid(row=idx // 3, column=idx % 3, padx=4, pady=4)

        for cat in TS.STYLE_CATEGORIES:
            tk.Button(cats, text=cat, command=lambda c0=cat: (setattr(self, '_active_cat', c0), _fill()),
                      bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=7, pady=3, cursor='hand2',
                      font=('Segoe UI', -9)).pack(side='left', padx=2)
        v_sq.trace_add('write', lambda *_: _fill())
        _fill()

    def _create_custom_style(self):
        self._close_style_popup()
        nm = simpledialog.askstring('Tạo phong cách dịch', 'Tên phong cách:', parent=self)
        if not nm or not nm.strip():
            return
        pr = simpledialog.askstring('Quy tắc phong cách', f'Hướng dẫn dịch cho "{nm.strip()}":', parent=self)
        if pr and pr.strip():
            TS.save_custom_style(nm.strip(), pr.strip())
            self.v_style.set(nm.strip())

    # =========================================================================
    # CONTROLS, FOOTER STATES & TIMING BREAKDOWN (§23, §24)
    # =========================================================================
    def _toggle_left_panel(self):
        self._left_collapsed = not self._left_collapsed
        if self._left_collapsed:
            self.h_pane.forget(self.left_col)
        else:
            self.h_pane.add(self.left_col, before=self.v_pane, minsize=300, width=370, stretch='never')

    def _toggle_adv(self):
        self._adv_open = not self._adv_open
        self.btn_adv.configure(text=('▾  Cấu hình nâng cao' if self._adv_open else '▸  Cấu hình nâng cao'))
        if self._adv_open:
            self.adv_box.pack(fill='x', pady=(4, 0))
        else:
            self.adv_box.pack_forget()

    def _set_speed_mode(self, mode):
        self.v_speed_mode.set(mode)
        self._style_speed_btns()
        # Suggest recommended model for mode (§05) ONLY if available, without locking manual selection!
        if self.v_provider.get() == 'Google Gemini':
            rec = {'Nhanh': 'gemini-3.5-flash-lite', 'Cân bằng': 'gemini-4-hydrogen', 'Chuyên sâu': 'gemini-helium'}.get(mode)
            vals = list(self.cb_model['values'] or [])
            if rec and rec in vals:
                self.v_model.set(rec)
                self._update_model_badge()

    def _style_speed_btns(self):
        p = self.tm.colors
        cur = self.v_speed_mode.get()
        for k, b in self._speed_btns.items():
            on = (k == cur)
            b.configure(bg=p['accent'] if on else p['card_bg'], fg=p['active_button_text'] if on else p['text_primary'])

    def _save_inst_preset(self):
        txt = self.txt_extra.get('1.0', 'end-1c').strip()
        if not txt:
            return
        nm = simpledialog.askstring('Lưu mẫu chỉ dẫn', 'Tên mẫu:', parent=self)
        if nm and nm.strip():
            d = TS.save_instruction_preset(nm.strip(), txt)
            self.cb_inst['values'] = list(d.keys())
            self.v_inst_preset.set(nm.strip())

    def _apply_inst_preset(self, _e=None):
        val = TS.load_instruction_presets().get(self.v_inst_preset.get(), '')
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
        self.v_src.set(self._track_map.get(self.v_src_disp.get(), 'S1'))
        self._selected_cue_id = None
        self._update_scope_ui()
        self._refresh_table()
        self._render_preview_frame()

    def _update_scope_ui(self):
        tk_id = self.v_src.get()
        n_all = len(subtitles(self.ui.m, tk_id))
        self.lbl_scope_all.configure(text=f'✓  Toàn bộ {n_all} dòng')
        self.cb_out['values'] = [f'Ghi đè {tk_id}', 'Tạo track mới (Song ngữ)']
        if self.v_out_mode.get().startswith('Ghi đè'):
            self.v_out_mode.set(f'Ghi đè {tk_id}')
        if self.state == 'idle':
            self._set_state('idle')

    def _open_ollama_manager(self):
        import ollama_manager as OM
        OM.open_ollama_model_manager(self, self.ui, on_changed=lambda _st: self._on_provider_change())

    def _start_ollama_bg(self):
        import ollama_manager as OM
        self.api_status_lbl.configure(text='● Đang khởi động dịch vụ Ollama nền…', fg=self.tm.colors['accent'])
        def _w():
            try:
                OM.OLLAMA.start_service(timeout_s=30.0)
                self.ui.q.put(lambda: self._on_provider_change() if self.winfo_exists() else None)
            except Exception as exc:
                self.ui.q.put(lambda e=str(exc): self.api_status_lbl.configure(text=f'● {e[:70]}', fg=self.tm.colors['status_warn']) if self.winfo_exists() else None)
        threading.Thread(target=_w, daemon=True).start()

    def _on_provider_change(self, init=False):
        prov = self.v_provider.get()
        p = self.tm.colors
        is_local = (prov == 'Qwen3 Offline (Ollama Local)')
        # Show/hide Cloud-only controls cleanly (§04, §11)
        if hasattr(self, '_r_wk'):
            if is_local:
                self._r_wk.pack_forget()
            elif not self._r_wk.winfo_ismapped():
                self._r_wk.pack(fill='x', pady=(0, 8))
        if hasattr(self, '_btn_quota') and self._btn_quota is not None:
            if is_local:
                self._btn_quota.pack_forget()
            elif not self._btn_quota.winfo_ismapped():
                self._btn_quota.pack(side='left', padx=(0, 4))
        if hasattr(self, 'local_card'):
            if is_local:
                if not self.local_card.winfo_ismapped():
                    self.local_card.pack(fill='x', pady=(0, 8), after=self._r_mt)
            else:
                self.local_card.pack_forget()

        if prov == 'Google Gemini':
            models = [m['id'] for m in self.ui.gemini.registry.models_for_task('translation')] or ['gemini-2.5-flash', 'gemini-2.5-pro']
            self.cb_model['values'] = models
            if self.v_model.get() not in models:
                self.v_model.set(models[0])
            self._update_model_badge()
        elif prov == 'Qwen3 Offline (Ollama Local)':
            models = ['qwen3:8b', 'qwen3:4b', 'qwen3:14b', 'qwen3:32b']
            self.cb_model['values'] = models
            if self.v_model.get() not in models:
                self.v_model.set('qwen3:8b')
            # Capture Tk StringVar on UI thread BEFORE entering worker thread (fixes RuntimeError!)
            cur_m = self.v_model.get()
            self._probe_gen += 1
            gen = self._probe_gen
            self.api_status_lbl.configure(text='● Đang kiểm tra Ollama (127.0.0.1:11434)…', fg=p['text_muted'])

            def _apply_ol(st):
                if not self.winfo_exists() or gen != self._probe_gen:
                    return
                p_cur = self.tm.colors
                if st['running']:
                    has_cur = cur_m in st['models']
                    msg = f"● Ollama v{st['version']} • {cur_m}: {'Sẵn sàng' if has_cur else 'Chưa tải'}"
                    col = p_cur['status_ok'] if has_cur else p_cur['status_warn']
                    sub = f"Thiết bị: {st['device_label']} • Lô: 15 câu · 1 inference tuần tự"
                elif st['installed_exe']:
                    msg, col = '● Ollama đã cài nhưng chưa chạy — nhấn Khởi động', p_cur['status_warn']
                    sub = '127.0.0.1:11434 chưa phản hồi • Không cần API Key'
                else:
                    msg, col = '● Chưa cài Ollama — mở Quản lý model để cài đặt', p_cur['status_err']
                    sub = 'Cần cài Ollama Windows để chạy Qwen3 Offline'
                self.api_status_lbl.configure(text=msg, fg=col)
                if hasattr(self, 'local_info_lbl'):
                    self.local_info_lbl.configure(text=sub)

            def _probe_ol():
                import ollama_manager as OM
                st = OM.OLLAMA.check_service(timeout=2.5, max_age_s=15.0, force=(not init))
                self.ui.q.put(lambda s=st: _apply_ol(s))

            self._rt.pool.submit_probe(_probe_ol)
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
            threading.Thread(target=lambda: (self.ui.gemini.sync_models(), self.ui.q.put(self._on_provider_change)), daemon=True).start()
        elif self.v_provider.get() == 'ChatGPT Account (Không cần API Key)':
            chatgpt_account_dialog.open_chatgpt_account_dialog(self.ui)

    def _build_cfg(self, retry_ids=None):
        src_trk = self.v_src.get()
        all_scene = subtitles(self.ui.m, src_trk)
        # MANDATORY §07: ALWAYS translate ALL cues of source track (never affected by row selection or search filter!)
        targets = [c for c in all_scene if c['id'] in retry_ids] if retry_ids else list(all_scene)

        sp = self.v_speed_mode.get()
        turbo_sp = {'Nhanh': 'Siêu nhanh', 'Cân bằng': 'Cân bằng', 'Chuyên sâu': 'Chính xác cao'}.get(sp, 'Cân bằng')
        ctx_lvl = {'Nhanh': 'Ít', 'Cân bằng': 'Cân bằng', 'Chuyên sâu': 'Chuyên sâu'}.get(sp, 'Cân bằng')
        is_ovr = self.v_out_mode.get().startswith('Ghi đè')
        out_mode = 'Thay thế Track nguồn bằng bản dịch' if is_ovr else 'Tạo Track dịch mới'
        dest_trk = src_trk if is_ovr else ('S2' if src_trk != 'S2' else 'S1')

        return {
            'src_track': src_trk, 'dest_track': dest_trk, 'output_mode': out_mode,
            'provider': self.v_provider.get(), 'model': self.v_model.get(),
            'review_model': self.prefs.get('review_model', 'gemini-4-carbon'),
            'style': self.v_style.get(), 'speed_mode': turbo_sp, 'context_level': ctx_lvl,
            'src_lang': self.v_src_lang.get(), 'dst_lang': self.v_dst_lang.get(),
            'detect_chars': bool(self.v_detect_chars.get()), 'opt_cps': bool(self.v_opt_cps.get()),
            'max_cps': int(self.v_max_cps.get() or 19), 'target_cps': int(self.v_target_cps.get() or 17),
            'single_line_enabled': bool(self.v_single_line.get()),
            'auto_condense': bool(self.v_auto_condense.get()),
            'auto_shrink_font': bool(self.v_auto_shrink.get()),
            'max_rewrite_attempts': int(self.v_max_retries.get() or 2),
            'apply_scope': self.v_apply_scope.get(),
            'post_clean': bool(self.v_post_clean.get()),
            'ai_review': bool(self.v_ai_review.get()), 'protect_manual': bool(self.v_protect_manual.get()),
            'use_cache': bool(self.v_use_cache.get()), 'workers': self.v_workers.get(),
            'allow_fallback': bool(self.v_allow_fallback.get()),
            'optimize_dubbing': bool(self.v_opt_dubbing.get()),
            'existing_translated': dict(self._resume_translated) if self._resume_translated else None,
            'extra_prompt': self.txt_extra.get('1.0', 'end-1c').strip(),
            'targets': targets, 'scene': all_scene,
            '_src_text_snap': {c['id']: c.get('text', '') for c in targets},
            '_video_file_snap': self.ui.m.get('file', ''),
            '_session_id': getattr(self.ui, 'session_id', ''),
        }

    # =========================================================================
    # SMART ONE LINE ACTIONS (§07, §10, §12)
    # =========================================================================
    def _one_line_cfg(self):
        return dict(
            SOL.DEFAULT_ONE_LINE_CONFIG,
            single_line_enabled=bool(self.v_single_line.get()),
            auto_condense=bool(self.v_auto_condense.get()),
            auto_shrink_font=bool(self.v_auto_shrink.get()),
            target_cps=int(self.v_target_cps.get() or 17),
            warning_cps=int(self.v_max_cps.get() or 19),
            max_rewrite_attempts=int(self.v_max_retries.get() or 2),
            apply_scope=self.v_apply_scope.get(),
        )

    def _active_dest_track(self):
        is_ovr = self.v_out_mode.get().startswith('Ghi đè')
        src_trk = self.v_src.get()
        return src_trk if is_ovr else ('S2' if src_trk != 'S2' else 'S1')

    def _apply_one_line_scope(self):
        """Apply Smart One Line formatting & width check across selected scope with single Undo (§10)."""
        trk = self._active_dest_track()
        scope = self.v_apply_scope.get() or SOL.APPLY_SCOPES[0]
        self.ui.mark()
        stats = SOL.apply_one_line_to_track(
            self.ui.m, track=trk, scope=scope,
            selected_ids=getattr(self.ui, 'ids', set()),
            current_clip_id=self._selected_cue_id,
            protect_manual=bool(self.v_protect_manual.get()),
            cfg=self._one_line_cfg(),
        )
        if hasattr(self.ui, 'commit_ai_batch'):
            self.ui.commit_ai_batch(tracks_changed=[trk], preserve_playhead=True, keep_player_running=True)
        self._refresh_table(force=True)
        self._render_preview_frame()
        self.ui.status(f"✓ Một dòng thông minh ({scope}): {stats['fits_one_line']}/{stats['total']} câu đạt • {stats['overflow_review']} vượt khung")

    def _restore_selected_translation(self):
        """Restore selected cue back to pre-condense / raw_translated text (§12)."""
        if not self._selected_cue_id:
            return
        trk = self._active_dest_track()
        c = next((x for x in subtitles(self.ui.m, trk) if x['id'] == self._selected_cue_id or x.get('pair') == self._selected_cue_id), None)
        if not c:
            return
        orig = (self._orig_edit_backup.get(c['id']) or c.get('raw_translated') or '').strip()
        if not orig:
            return
        self.ui.mark()
        c['text'] = orig
        c['tts_stale'] = True
        self.v_edit_dst.set(orig)
        self._refresh_table(force=True)
        self._render_preview_frame()

    def _condense_selected_cue(self):
        """Run meaning-preserving single-line condensation on the currently selected cue off UI thread (§07, §12)."""
        if self._single_busy or not self._selected_cue_id:
            return
        trk = self._active_dest_track()
        c = next((x for x in subtitles(self.ui.m, trk) if x['id'] == self._selected_cue_id or x.get('pair') == self._selected_cue_id), None)
        if not c or not (c.get('text') or '').strip():
            return
        self._single_busy = True
        import studio_core as C
        import translation_repair_engine as TRE
        cw, ch = C.canvas_dims(self.ui.m)
        src_txt = TRE.resolve_immutable_source_text(self.ui.m, c, c)
        cur_txt = c.get('text', '')
        self._orig_edit_backup.setdefault(c['id'], cur_txt)
        glossary = TRE.get_video_glossary(self.ui.m)
        ol_cfg = self._one_line_cfg()
        dur_ms = int(c['b']) - int(c['a'])
        st = dict(c.get('style') or {})
        self.ui.status('↻ Đang rút gọn câu đang chọn thành 1 dòng…')

        def _bg():
            res = SOL.condense_single_line_via_local_ai(
                src_txt, cur_txt, dur_ms, st, cw, ch, glossary=glossary, cfg=ol_cfg,
            )
            def _ui():
                self._single_busy = False
                if not self.winfo_exists():
                    return
                if res.get('changed') and res.get('text'):
                    self.ui.mark()
                    c['text'] = res['text']
                    c['tts_stale'] = True
                    c['one_line_status'] = res['fit']['status']
                    self.v_edit_dst.set(res['text'])
                    if hasattr(self.ui, 'commit_ai_batch'):
                        self.ui.commit_ai_batch(tracks_changed=[trk], preserve_playhead=True, keep_player_running=True)
                    self._refresh_table(force=True)
                    self._render_preview_frame()
                    self.ui.status(f"✓ Đã rút gọn 1 dòng ({res['fit']['char_count']} ký tự, CPS {res['fit']['cps']})")
                else:
                    self.ui.status('Câu đã gọn hoặc không thể rút gọn thêm mà vẫn giữ nguyên nghĩa.')
            self.ui.q.put(_ui)

        threading.Thread(target=_bg, name='tunvn_condense_one', daemon=True).start()

    def _condense_all_long_cues(self):
        """Batch-condense ONLY overflowing / long cues in the destination track off UI thread (§07, §11, §12)."""
        if self._single_busy:
            return
        trk = self._active_dest_track()
        import studio_core as C
        import translation_repair_engine as TRE
        cw, ch = C.canvas_dims(self.ui.m)
        ol_cfg = self._one_line_cfg()
        cues = subtitles(self.ui.m, trk)
        long_cues = []
        for c in cues:
            if self.v_protect_manual.get() and c.get('manual'):
                continue
            fit = SOL.measure_single_line_fit(c.get('text', ''), c.get('style'), cw, ch, int(c['b']) - int(c['a']), ol_cfg)
            if fit['needs_condense']:
                long_cues.append(c)
        if not long_cues:
            self._apply_one_line_scope()
            return
        self._single_busy = True
        glossary = TRE.get_video_glossary(self.ui.m)
        self.ui.status(f'↻ Đang tối ưu một dòng cho {len(long_cues)} câu quá dài…')

        def _bg():
            updates = []
            for c in long_cues:
                src_txt = TRE.resolve_immutable_source_text(self.ui.m, c, c)
                res = SOL.condense_single_line_via_local_ai(
                    src_txt, c.get('text', ''), int(c['b']) - int(c['a']),
                    c.get('style'), cw, ch, glossary=glossary, cfg=ol_cfg,
                )
                if res.get('changed') and res.get('text'):
                    updates.append((c, res['text'], res['fit']))
            def _ui():
                self._single_busy = False
                if not self.winfo_exists():
                    return
                if updates:
                    self.ui.mark()
                    for c_obj, nt, ft in updates:
                        self._orig_edit_backup.setdefault(c_obj['id'], c_obj.get('text', ''))
                        c_obj['text'] = nt
                        c_obj['tts_stale'] = True
                        c_obj['one_line_status'] = ft['status']
                stats = SOL.apply_one_line_to_track(
                    self.ui.m, track=trk, scope=self.v_apply_scope.get(),
                    protect_manual=bool(self.v_protect_manual.get()), cfg=ol_cfg,
                )
                if hasattr(self.ui, 'commit_ai_batch'):
                    self.ui.commit_ai_batch(tracks_changed=[trk], preserve_playhead=True, keep_player_running=True)
                self._refresh_table(force=True)
                self._render_preview_frame()
                self.ui.status(f"✓ Tối ưu 1 dòng: rút gọn {len(updates)} câu • Đạt {stats['fits_one_line']}/{stats['total']} • Vượt khung {stats['overflow_review']}")
            self.ui.q.put(_ui)

        threading.Thread(target=_bg, name='tunvn_condense_all', daemon=True).start()

    def _update_model_badge(self):
        mid = self.v_model.get().strip()
        if self.v_provider.get() == 'Google Gemini':
            reg = self.ui.gemini.registry
            info = reg.models.get(mid)
            role_b, tier_b, desc = reg.get_model_badges(mid, info)
            conn = 'Đã kết nối' if self.ui.gemini.has_key else 'Chưa có API Key'
            self.api_status_lbl.configure(
                text=f'● {conn} • [{role_b} · {tier_b}] {desc}',
                fg=self.tm.colors['status_ok'] if self.ui.gemini.has_key else self.tm.colors['status_warn'],
            )

    def _test_connection(self):
        if self.v_provider.get() == 'Google Gemini':
            def _w():
                try:
                    t0 = time.perf_counter()
                    self.ui.gemini.validate_credentials()
                    ms = int((time.perf_counter() - t0) * 1000)
                    self.ui.q.put(lambda: self.api_status_lbl.configure(
                        text=f'● Kết nối Google Gemini OK ({ms} ms) • {self.v_model.get()}',
                        fg=self.tm.colors['status_ok'],
                    ))
                except Exception as exc:
                    self.ui.q.put(lambda e=str(exc): self._show_quota_modal('Kiểm tra kết nối', e, 0, 0))
            threading.Thread(target=_w, daemon=True).start()

    def _open_quota_page(self):
        import webbrowser
        webbrowser.open('https://aistudio.google.com/apikey')

    def _open_char_memory(self):
        import character_memory as CM
        CM.open_character_memory_dialog(self, self.tm, self.ui.char_memory)

    def _reset_model_defaults(self):
        self.v_provider.set('Google Gemini')
        self.v_speed_mode.set('Cân bằng')
        self._style_speed_btns()
        self.v_workers.set('16')
        self.v_allow_fallback.set(False)
        self.v_opt_dubbing.set(True)
        self.v_ai_review.set(False)
        self.v_model.set('gemini-4-hydrogen')
        self._update_model_badge()

    def _show_quota_modal(self, title, err_msg, done_cnt, total_cnt):
        """Theme-synced Quota / Pause Modal (§12) — NEVER shows raw JSON popups!"""
        p = self.tm.colors
        win = tk.Toplevel(self, bg=p['modal_bg'])
        win.title(f'TV | {title}')
        win.transient(self)
        win.grab_set()
        win.geometry('500x265')
        fr = tk.Frame(win, bg=p['modal_bg'], padx=18, pady=16)
        fr.pack(fill='both', expand=True)
        tk.Label(fr, text=title.upper(), bg=p['modal_bg'], fg=p['status_warn'],
                 font=('Segoe UI Bold', -13), anchor='w').pack(fill='x', pady=(0, 6))
        rem = max(0, total_cnt - done_cnt)
        info_txt = (
            f'Model: {self.v_model.get()}\n'
            f'Đã dịch: {done_cnt}/{total_cnt} câu  •  Còn lại: {rem} câu\n'
            f'Kết quả đã dịch được giữ nguyên trong phiên để tiếp tục.'
        ) if total_cnt > 0 else f'Model: {self.v_model.get()}'
        tk.Label(fr, text=info_txt, bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11), justify='left', anchor='w').pack(fill='x', pady=(0, 6))
        clean_err = str(err_msg or '')
        if '{' in clean_err and '"error"' in clean_err:
            clean_err = clean_err.split('{', 1)[0].strip() or 'API đang giới hạn yêu cầu tạm thời.'
        tk.Label(fr, text=clean_err[:220], bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10), justify='left', anchor='w', wraplength=455, padx=8, pady=6).pack(fill='x', pady=(0, 14))
        bar = tk.Frame(fr, bg=p['modal_bg']); bar.pack(fill='x', side='bottom')
        tk.Button(bar, text='Mở trang hạn mức', command=self._open_quota_page, bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')
        tk.Button(bar, text='Tiếp tục sau', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=12, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='right')
        tk.Button(bar, text='Thử lại / Tiếp tục', command=lambda: (win.destroy(), self._start_translation()),
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='right', padx=(0, 8))
        win.bind('<Escape>', lambda _e: win.destroy())

    def _toggle_pause_translation(self):
        if self.runner and self.runner.running:
            paused = self.runner.toggle_pause()
            self._set_state('paused' if paused else 'running')

    def _start_translation(self, retry_ids=None):
        if self.state in ('running', 'paused'):
            if self.runner:
                self.runner.cancel()
            return
        if self._rt.is_running('translate'):
            mb.showinfo('Dịch phụ đề', 'Tác vụ dịch phụ đề đang chạy nền — không mở tác vụ trùng lặp.', parent=self)
            return
        cfg = self._build_cfg(retry_ids=retry_ids)
        if not cfg['targets']:
            mb.showinfo('Dịch phụ đề', 'Track nguồn chưa có câu phụ đề nào.', parent=self)
            return
        if self.v_save_def.get():
            self._TR.save_trans_prefs({
                'provider': cfg['provider'], 'model': cfg['model'], 'style': cfg['style'],
                'speed_mode': self.v_speed_mode.get(), 'src_lang': cfg['src_lang'], 'dst_lang': cfg['dst_lang'],
                'opt_cps': cfg['opt_cps'], 'max_cps': cfg['max_cps'], 'target_cps': int(self.v_target_cps.get()),
                'single_line_enabled': bool(self.v_single_line.get()),
                'auto_condense': bool(self.v_auto_condense.get()),
                'auto_shrink_font': bool(self.v_auto_shrink.get()),
                'max_rewrite_attempts': int(self.v_max_retries.get()),
                'apply_scope': self.v_apply_scope.get(),
                'detect_chars': cfg['detect_chars'],
                'post_clean': cfg['post_clean'], 'protect_manual': cfg['protect_manual'],
                'workers': cfg['workers'], 'save_default': True,
            })

        self.prog_strip.pack(side='bottom', fill='x', before=self._foot)
        self.pb['value'] = 3
        self.pct_lbl.configure(text='3%')
        self._set_state('running')

        self.runner = self._TR.TranslationJobRunner(
            self.ui, cfg, on_progress=self._on_progress, on_done=self._on_done, on_error=self._on_error,
        )
        self.runner.start()

    def _show_timing_details(self):
        rep = self.last_report or {}
        ts = rep.get('turbo_stats') or {}
        msg = (
            f"Model sử dụng: {rep.get('model', self.v_model.get())}\n"
            f"Tổng thời gian thực tế: {rep.get('elapsed', 0.0):.2f} giây\n"
            f"Đã dịch thành công: {rep.get('written', 0)}/{rep.get('requested', 0)} câu\n"
            f"Số câu lỗi / bỏ qua sửa tay: {rep.get('failed', 0)} / {rep.get('skipped_manual', 0)}\n"
            f"Số lần gọi API lô: {ts.get('api_batches', '-')}\n"
            f"Tái sử dụng từ Cache: {ts.get('cache_hits', 0)} câu"
        )
        mb.showinfo('Chi tiết thời gian xử lý', msg, parent=self)

    def _set_state(self, st):
        self.state = st
        p = self.tm.colors
        for w in self.foot_left.winfo_children():
            w.destroy()
        for w in self.foot_right.winfo_children():
            w.destroy()

        def mk(text, cmd, accent=False, outline=False, danger=False):
            if danger:
                bg, fg, hl = p['status_err'], '#FFFFFF', 0
            elif accent:
                bg, fg, hl = p['accent'], p['active_button_text'], 0
            elif outline:
                bg, fg, hl = p['title_bar_bg'], p['text_primary'], 1
            else:
                bg, fg, hl = p['card_bg'], p['text_primary'], 0
            b = tk.Button(
                self.foot_right, text=text, command=cmd, bg=bg, fg=fg,
                activebackground=p['accent_hover'] if accent else p['hover_bg'],
                bd=0, highlightthickness=hl, highlightbackground=p['border_primary'],
                padx=16, pady=8, cursor='hand2', font=('Segoe UI Semibold', -11),
            )
            b.pack(side='left', padx=(8, 0))
            return b

        n_all = len(subtitles(self.ui.m, self.v_src.get()))
        if st == 'idle':
            self.badge.configure(text='● Sẵn sàng', fg=p['status_ok'])
            tk.Checkbutton(self.foot_left, text='Lưu cấu hình mặc định', variable=self.v_save_def,
                           bg=p['title_bar_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
                           activebackground=p['title_bar_bg'], font=('Segoe UI', -11)).pack(side='left')
            mk('Đóng', self._on_close)
            if hasattr(self.ui, 'trans_repair') and self.ui.trans_repair is not None:
                import translation_repair_engine as _TRE
                _TRE.SmartRepairButton(self.foot_right, self.ui, self.ui.trans_repair, compact=False).pack(side='left', padx=(8, 0))
            mk(f'Dịch toàn bộ {n_all} dòng', self._start_translation, accent=True)
        elif st == 'running':
            self.badge.configure(text='● Đang dịch…', fg=p['accent'])
            self.foot_run_lbl = tk.Label(self.foot_left, text=f'Đang xử lý {n_all} dòng…',
                                         bg=p['title_bar_bg'], fg=p['text_secondary'], font=('Segoe UI', -11))
            self.foot_run_lbl.pack(side='left')
            mk('Thu nhỏ chạy nền', self._on_close)
            mk('⏸ Tạm dừng', self._toggle_pause_translation)
            mk('Dừng', self._start_translation, danger=True)
        elif st == 'paused':
            self.badge.configure(text='● Đang tạm dừng', fg=p['status_warn'])
            self.foot_run_lbl = tk.Label(self.foot_left, text='Đã tạm dừng — giữ nguyên các câu đã dịch.',
                                         bg=p['title_bar_bg'], fg=p['status_warn'], font=('Segoe UI', -11))
            self.foot_run_lbl.pack(side='left')
            mk('Thu nhỏ chạy nền', self._on_close)
            mk('▶ Tiếp tục', self._toggle_pause_translation, accent=True)
            mk('Dừng', self._start_translation, danger=True)
        elif st == 'done':
            rep = self.last_report or {}
            el = float(rep.get('elapsed', 0.0))
            m_el, s_el = int(el // 60), el % 60
            t_str = f'{m_el} phút {s_el:.1f} giây' if m_el else f'{s_el:.1f} giây'
            tk.Label(self.foot_left, text=f'⏱  {t_str}   |', bg=p['title_bar_bg'], fg=p['text_secondary'],
                     font=('Segoe UI', -11)).pack(side='left')
            tk.Button(self.foot_left, text='Chi tiết ▾', command=self._show_timing_details,
                      bg=p['title_bar_bg'], fg=p['text_primary'], bd=0, padx=6, cursor='hand2',
                      font=('Segoe UI Semibold', -11)).pack(side='left')
            if rep.get('failed', 0) > 0:
                self.badge.configure(text=f"● Có {rep['failed']} lỗi cần xử lý", fg=p['status_warn'])
                mk('Đóng', self._on_close)
                if hasattr(self.ui, 'trans_repair') and self.ui.trans_repair is not None:
                    import translation_repair_engine as _TRE
                    _TRE.SmartRepairButton(self.foot_right, self.ui, self.ui.trans_repair, compact=False).pack(side='left', padx=(8, 0))
                mk(f"Dịch lại {rep['failed']} câu lỗi", lambda: self._start_translation(retry_ids=set(rep.get('failed_ids', []))), accent=True)
            else:
                self.badge.configure(text='● Đã cập nhật Timeline', fg=p['status_ok'])
                mk('Đóng', self._on_close)
                if hasattr(self.ui, 'trans_repair') and self.ui.trans_repair is not None:
                    import translation_repair_engine as _TRE
                    _TRE.SmartRepairButton(self.foot_right, self.ui, self.ui.trans_repair, compact=False).pack(side='left', padx=(8, 0))
                mk('Dịch lại toàn bộ', self._start_translation, outline=True)
                mk('Mở Timeline  →', self._on_close, accent=True)
        elif st == 'error':
            self.badge.configure(text='● Có lỗi cần xử lý', fg=p['status_err'])
            tk.Label(self.foot_left, text='Đã bảo toàn toàn bộ phụ đề gốc.', bg=p['title_bar_bg'],
                     fg=p['status_warn'], font=('Segoe UI', -11)).pack(side='left')
            mk('Đóng', self._on_close)
            mk('Thử lại', self._start_translation, accent=True)

    def _on_progress(self, _step, pct, stage, _log_msg, done_cnt, elapsed):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct
        self.pct_lbl.configure(text=f'{pct}%  ({elapsed:.1f}s)')
        self.stage_lbl.configure(text=stage)
        if hasattr(self, 'foot_run_lbl') and self.foot_run_lbl.winfo_exists():
            self.foot_run_lbl.configure(text=f'⏱ {elapsed:.1f}s  •  {pct}%  •  {done_cnt} câu')

    def _on_done(self, rep):
        if not self.winfo_exists():
            return
        self.last_report = rep
        if rep.get('partial_translated'):
            self._resume_translated.update(rep['partial_translated'])
        if not rep.get('failed') and not rep.get('partial_error'):
            self._resume_translated.clear()
        self.prog_strip.pack_forget()
        self._refresh_table()
        self._render_preview_frame()
        self._set_state('done')
        if hasattr(self.ui, 'ai_recovery') and self.ui.ai_recovery is not None:
            try:
                self.ui.ai_recovery.audit_after_task(
                    'translate', total_items=int(rep.get('requested', 0) or len(subtitles(self.ui.m, self.v_src.get()))),
                    model=str(self.v_model.get()), elapsed_s=float(rep.get('elapsed', 0.0)), track_id='S2',
                    open_dialog=False,
                )
            except Exception:
                pass
        # Smart Translation Repair: auto-detect errors, inline toast & badge update (NEVER auto-pops AI review modal §02, §06)
        if hasattr(self.ui, 'trans_repair') and self.ui.trans_repair is not None:
            try:
                self.ui.trans_repair.on_translation_completed(rep)
            except Exception:
                pass
        if rep.get('partial_error'):
            self._show_quota_modal(
                'Tạm dừng dịch thuật',
                str(rep['partial_error']),
                int(rep.get('written', 0)),
                int(rep.get('requested', 0)),
            )

    def _on_error(self, err):
        if not self.winfo_exists():
            return
        self.prog_strip.pack_forget()
        if err != '__CANCELLED__':
            n_all = len(subtitles(self.ui.m, self.v_src.get()))
            s_err = str(err or '')
            if s_err.startswith('__OLLAMA__:') or self.v_provider.get() == 'Qwen3 Offline (Ollama Local)':
                import ollama_manager as OM
                parts = s_err.split(':', 2)
                ekind = parts[1] if (s_err.startswith('__OLLAMA__:') and len(parts) >= 3) else 'not_running'
                emsg = parts[2] if (s_err.startswith('__OLLAMA__:') and len(parts) >= 3) else s_err
                OM.show_ollama_error_modal(
                    self, self.ui, ekind, self.v_model.get(), len(self._resume_translated), n_all, emsg,
                    on_retry=self._start_translation,
                    on_switch_4b=lambda: (self.v_model.set('qwen3:4b'), self._start_translation()),
                    on_changed=lambda _st: self._on_provider_change(),
                )
            else:
                self._show_quota_modal('Tạm dừng dịch thuật', s_err, len(self._resume_translated), n_all)
        self._set_state('error' if err != '__CANCELLED__' else 'idle')

    def _apply_treeview_style(self):
        p = self.tm.colors
        st = ttk.Style(self)
        try:
            st.theme_use('clam')
        except Exception:
            pass
        st.configure(
            'DMSub.Treeview',
            background=p['secondary_panel_bg'],
            fieldbackground=p['secondary_panel_bg'],
            foreground=p['text_primary'],
            borderwidth=0,
            rowheight=28,
            font=('Segoe UI', -11),
        )
        st.map(
            'DMSub.Treeview',
            background=[('selected', p['accent_bg'])],
            foreground=[('selected', p['text_primary'])],
        )
        st.configure(
            'DMSub.Treeview.Heading',
            background=p['main_panel_bg'],
            foreground=p['text_secondary'],
            relief='flat',
            font=('Segoe UI Semibold', -10),
        )
        st.map('DMSub.Treeview.Heading', background=[('active', p['hover_bg'])])

    def _on_theme_changed(self, _tm=None):
        """Instant live ThemeManager synchronization across all 5 studio zones."""
        if not self.winfo_exists():
            return
        p = self.tm.colors
        try:
            self._apply_treeview_style()
            self.configure(bg=p['app_bg'])
            for w in (self._hdr, self._foot, self.foot_left, self.foot_right):
                w.configure(bg=p['title_bar_bg'])
            self.left_col.configure(bg=p['main_panel_bg'])
            self._l_cv.configure(bg=p['main_panel_bg'])
            self._l_inner.configure(bg=p['main_panel_bg'])
            self.scope_card.configure(bg=p['accent_bg'], highlightbackground=p['accent'])
            self.lbl_scope_all.configure(bg=p['accent_bg'], fg=p['text_primary'])
            self.preview_zone.configure(bg=p['app_bg'])
            self._prev_bar.configure(bg=p['app_bg'])
            self.table_zone.configure(bg=p['secondary_panel_bg'])
            self._tbl_tb.configure(bg=p['secondary_panel_bg'])
            self._ed_bar.configure(bg=p['main_panel_bg'], highlightbackground=p['border_primary'])
            self._style_speed_btns()
            self._set_state(self.state)
        except Exception:
            pass

    def on_reopen(self, target_clip=None):
        """Panel Reuse (§03): restores hidden Translation Studio in <15ms without rebuilding widgets."""
        if target_clip is not None:
            self.target_clip = target_clip
        vid_name = Path(self.ui.m.get('file') or 'Untitled').name if self.ui.m.get('file') else 'Chưa mở video'
        if vid_name != self._vid_name:
            self._vid_name = vid_name
            self.title(f'TV | Dịch phụ đề | {vid_name}')
            if hasattr(self, 'lbl_vid_name'):
                self.lbl_vid_name.configure(text=vid_name)
        self._refresh_tracks()
        self._update_scope_ui()
        if not (self.runner and self.runner.running):
            self._refresh_table(force=False)
            self._on_provider_change(init=True)
        else:
            snap = getattr(self.runner, '_last_progress_snap', None) or {}
            if snap:
                self._on_progress(
                    snap.get('step', 3), snap.get('pct', 0), snap.get('stage', 'Đang dịch…'),
                    '', snap.get('done', 0), snap.get('elapsed', 0.0),
                )
            self._set_state('paused' if self.runner.is_paused else 'running')
        self._render_preview_frame()
        self.deiconify()
        self.lift()
        try:
            self.focus_set()
        except Exception:
            pass

    def _on_close(self):
        """Panel Reuse (§03): hides window cleanly (zero widget teardown/recreation lag on reopen!)."""
        self._close_style_popup()
        self._probe_gen += 1
        for attr in ('_search_timer', '_tbl_search_timer', '_tbl_chunk_after'):
            tid = getattr(self, attr, None)
            if tid:
                try:
                    self.after_cancel(tid)
                except Exception:
                    pass
                setattr(self, attr, None)
        self._save_layout()
        self.withdraw()
