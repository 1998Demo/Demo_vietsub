"""TunVN • AI Upscale & Export 8K Professional Dialog (Midnight Violet 2-Column UI, Theme-Synced).
- Left Column (42%): Live Video Preview + [Gốc | Sau xử lý | So sánh] Split Compare + Source -> Output dims
- Right Column (58%): File/Format/Folder + 5 Tabs [Video | Âm thanh | AI nâng nét | Nâng cao | Hàng loạt]
- Visual Resolution Cards [Gốc | HD | Full HD | 2K | 4K | 8K] supporting 9:16 & 16:9 up to 4320x7680 / 7680x4320
- Real Hardware Encoder Verification (hevc_nvenc / av1_nvenc / libx265) + In-App Real-ESRGAN Model Manager
- Fixed Bottom Bar with live summary, real frame progress bar, and dynamic [Xuất 8K / 4K / Full HD] button."""
from copy import deepcopy
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk
from PIL import Image, ImageTk

import ai_upscale_manager as AUM
import branding_manager as BM
import export_engine as EE
import studio_core as C


class SmartExportDialog(tk.Toplevel):
    """TV TunVN | Xuất video — 2-Column 8K Professional Export & AI Upscale Window."""

    TABS = ('Video', 'Âm thanh', 'AI nâng nét', 'Nâng cao', 'Hàng loạt')

    def __init__(self, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['app_bg'])
        self.title(f'{BM.APP_NAME} | Xuất video')
        self.transient(ui.r)
        if hasattr(ui, 'brand'):
            ui.brand.apply_window_icon(self)
        self._bg_role = 'app_bg'
        self._theme_manager = self.tm
        self.tm.register(self, bg='app_bg')
        self.tm.track_window(self)

        # Responsive sizing (clamped cleanly for 1366x768 and high-DPI screens §01)
        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw = min(1220, sw - 48)
        dh = min(780, sh - 76)
        dw, dh = max(920, dw), max(640, dh)
        x = max(8, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(8, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(900, 620)

        self.probe = getattr(ui, '_export_probe', None)
        if self.probe is None:
            self.probe = EE.HardwareEncoderProbe()
            ui._export_probe = self.probe
        self.probe.probe()

        self.runner = None
        self.running = False
        self.last_report = None
        self.active_tab = self.TABS[0]
        self.batch_items = []
        self._tab_btns = {}
        self._tab_frames = {}
        self._res_cards = {}
        self._prev_orig = None
        self._prev_enh = None
        self._prev_photo = None
        self._prev_mode = 'So sánh'
        self._split_pos = 0.50

        self._init_vars()
        self._build_header()
        self._build_body()
        self._build_footer()
        self._switch_tab('Video')
        self._select_res_tier(self.v_res_tier.get())
        self.after(60, self._load_preview_frame)

        self.tm.subscribe(self._on_theme_change, owner=self)
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _init_vars(self):
        m = self.ui.m
        base_stem = (
            self.ui.project_name
            if self.ui.project_name and self.ui.project_name != 'Untitled Project'
            else (Path(m['file']).stem if m.get('file') else 'TunVN_Export')
        )
        default_dir = str(Path(m['file']).parent) if m.get('file') else str(Path.home() / 'Videos')
        cw, ch = C.canvas_dims(m) if m.get('file') else (int(self.ui.canvas_cfg.get('w', 1080)), int(self.ui.canvas_cfg.get('h', 1920)))
        self._src_w, self._src_h = cw, ch
        self._src_fps = float(m.get('fps') or 25.0)

        self.v_auto_opt = tk.BooleanVar(value=True)
        self.v_name = tk.StringVar(value=base_stem + '_DM')
        self.v_dir = tk.StringVar(value=default_dir)
        self.v_container = tk.StringVar(value='MP4')
        self.v_res_tier = tk.StringVar(value='Gốc')
        self.v_aspect = tk.StringVar(value='Auto')
        self.v_w = tk.StringVar(value=str(cw))
        self.v_h = tk.StringVar(value=str(ch))
        self.v_lock_ar = tk.BooleanVar(value=True)
        self.v_fit = tk.StringVar(value='Fit')
        fps_str = f'{int(round(self._src_fps))} FPS · Gốc' if abs(self._src_fps - round(self._src_fps)) < 0.05 else f'{self._src_fps:.2f} FPS · Gốc'
        self._orig_fps_label = fps_str
        self.v_fps = tk.StringVar(value=fps_str)
        self.v_vcodec = tk.StringVar(value='H.265 / HEVC')
        self.v_quality = tk.StringVar(value='Cao')
        self.v_rate_mode = tk.StringVar(value='Auto')
        self.v_crf = tk.IntVar(value=18)
        self.v_engine = tk.StringVar(value='Tự động')
        self.v_faststart = tk.BooleanVar(value=True)

        # AI Upscale vars (§05)
        self.v_upscale_on = tk.BooleanVar(value=True)
        self.v_scale_mult = tk.StringVar(value='Auto')
        self.v_ai_model = tk.StringVar(value='General x4v3 – Cân bằng')
        self.v_scaler = tk.StringVar(value='lanczos')
        self.v_sharpen = tk.IntVar(value=20)
        self.v_denoise = tk.IntVar(value=10)
        self.v_detail = tk.IntVar(value=25)
        self.v_ai_strength = tk.IntVar(value=75)
        self.v_tile = tk.StringVar(value='Auto')
        self.v_keep_face = tk.BooleanVar(value=True)
        self.v_keep_color = tk.BooleanVar(value=True)

        # Audio vars (§15)
        self.v_audio_mode = tk.StringVar(value='Video kèm âm thanh')
        self.v_acodec = tk.StringVar(value='AAC')
        self.v_abitrate = tk.StringVar(value='192')
        self.v_arate = tk.StringVar(value='48000')
        self.v_achannels = tk.StringVar(value='Stereo')
        self.v_limit = tk.BooleanVar(value=True)
        self.v_norm = tk.BooleanVar(value=False)
        self.v_duck = tk.BooleanVar(value=False)
        self.v_rm_orig = tk.BooleanVar(value=False)

    # =========================================================================
    # HEADER (TV TunVN | Xuất video   [✨ Tự động tối ưu] [✕])
    # =========================================================================
    def _build_header(self):
        p = self.tm.colors
        hdr = tk.Frame(self, bg=p['header_bg'], height=48, padx=16)
        hdr.pack(fill='x')
        hdr.pack_propagate(False)

        tk.Label(hdr, text='TV', bg=p['header_bg'], fg='#FF2B3A', font=('Segoe UI Black', -16)).pack(side='left')
        tk.Label(hdr, text=' TunVN', bg=p['header_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -15)).pack(side='left')
        tk.Label(hdr, text='  |  Xuất video', bg=p['header_bg'], fg=p['text_secondary'], font=('Segoe UI Semibold', -14)).pack(side='left')

        tk.Button(hdr, text='✕', command=self._on_close, bg=p['header_bg'], fg=p['text_secondary'],
                  activebackground=p['status_err'], activeforeground='#FFFFFF', bd=0, padx=8, pady=4,
                  cursor='hand2', font=('Segoe UI Semibold', -13)).pack(side='right')
        tk.Checkbutton(
            hdr, text='✨ Tự động tối ưu', variable=self.v_auto_opt, command=self._apply_auto_optimize,
            bg=p['header_bg'], fg=p['accent'], selectcolor=p['input_bg'],
            activebackground=p['header_bg'], activeforeground=p['accent'],
            bd=0, cursor='hand2', font=('Segoe UI Semibold', -10),
        ).pack(side='right', padx=(0, 12))
        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

    # =========================================================================
    # 2-COLUMN BODY (42% Left Preview | 58% Right Config)
    # =========================================================================
    def _build_body(self):
        p = self.tm.colors
        body = tk.Frame(self, bg=p['app_bg'], padx=14, pady=12)
        body.pack(fill='both', expand=True)
        body.columnconfigure(0, weight=42, uniform='expcol')
        body.columnconfigure(1, weight=58, uniform='expcol')
        body.rowconfigure(0, weight=1)

        # ---- LEFT COLUMN: PREVIEW & BEFORE/AFTER COMPARE ----
        left = tk.Frame(body, bg=p['main_panel_bg'], padx=12, pady=10,
                        highlightthickness=1, highlightbackground=p['border_primary'])
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 10))

        lhdr = tk.Frame(left, bg=p['main_panel_bg'])
        lhdr.pack(fill='x', pady=(0, 8))
        tk.Label(lhdr, text='Xem trước', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')
        ar_txt = '9:16' if self._src_h > self._src_w else '16:9'
        self.lbl_ar_badge = tk.Label(lhdr, text=ar_txt, bg=p['card_bg'], fg=p['text_secondary'],
                                     padx=7, pady=2, font=('Segoe UI Semibold', -9))
        self.lbl_ar_badge.pack(side='right')

        # Mode switcher: [Gốc] [Sau xử lý] [So sánh]
        mbar = tk.Frame(left, bg=p['input_bg'], padx=2, pady=2)
        mbar.pack(fill='x', pady=(0, 8))
        self._pm_btns = {}
        for pm in ('Gốc', 'Sau xử lý', 'So sánh'):
            b = tk.Button(mbar, text=pm, command=lambda m0=pm: self._set_preview_mode(m0),
                          bg=p['accent'] if pm == self._prev_mode else p['input_bg'],
                          fg=p['active_button_text'] if pm == self._prev_mode else p['text_secondary'],
                          bd=0, pady=3, cursor='hand2', font=('Segoe UI Semibold', -9))
            b.pack(side='left', fill='x', expand=True, padx=1)
            self._pm_btns[pm] = b

        self.prev_cv = tk.Canvas(left, bg=p.get('video_bg', p['app_bg']), highlightthickness=0, bd=0, cursor='sb_h_double_arrow')
        self.prev_cv.pack(fill='both', expand=True)
        self.prev_cv.bind('<Configure>', lambda _e: self._redraw_preview())
        self.prev_cv.bind('<B1-Motion>', self._on_split_drag)
        self.prev_cv.bind('<Button-1>', self._on_split_drag)

        # Bottom preview controls: [Thử 1 khung hình] + Source -> Output badge
        pfoot = tk.Frame(left, bg=p['main_panel_bg'])
        pfoot.pack(fill='x', pady=(8, 0))
        tk.Button(pfoot, text='✨ Thử 1 khung hình', command=self._load_preview_frame,
                  bg=p['card_bg'], fg=p['accent'], bd=0, padx=10, pady=4, cursor='hand2',
                  font=('Segoe UI Semibold', -9)).pack(side='left')
        self.lbl_prev_hint = tk.Label(pfoot, text='Kéo thanh chia để so sánh', bg=p['main_panel_bg'],
                                      fg=p['text_muted'], font=('Segoe UI', -9))
        self.lbl_prev_hint.pack(side='right')

        dims_box = tk.Frame(left, bg=p['card_bg'], padx=10, pady=7,
                            highlightthickness=1, highlightbackground=p['border_secondary'])
        dims_box.pack(fill='x', pady=(8, 0))
        self.lbl_dims_flow = tk.Label(
            dims_box, text=f'Nguồn  {self._src_w} × {self._src_h}   →   Đầu ra  {self._src_w} × {self._src_h}',
            bg=p['card_bg'], fg=p['accent'], font=('Segoe UI Semibold', -11),
        )
        self.lbl_dims_flow.pack()

        # ---- RIGHT COLUMN: FILE BAR + 5 TABS + SCROLLABLE CONFIG ----
        right = tk.Frame(body, bg=p['main_panel_bg'], padx=14, pady=10,
                         highlightthickness=1, highlightbackground=p['border_primary'])
        right.grid(row=0, column=1, sticky='nsew')

        # Top File & Folder Bar (§02)
        r1 = tk.Frame(right, bg=p['main_panel_bg']); r1.pack(fill='x', pady=(0, 6))
        tk.Label(r1, text='Tên video', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        tk.Entry(r1, textvariable=self.v_name, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['accent'], bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                 font=('Segoe UI', -11)).pack(side='left', fill='x', expand=True, ipady=4, padx=(0, 8))
        cb_fmt = ttk.Combobox(r1, textvariable=self.v_container, values=['MP4', 'MKV', 'MOV'], state='readonly', width=7)
        cb_fmt.pack(side='left')
        cb_fmt.bind('<<ComboboxSelected>>', lambda _e: self._refresh_plan())

        r2 = tk.Frame(right, bg=p['main_panel_bg']); r2.pack(fill='x', pady=(0, 8))
        tk.Label(r2, text='Lưu tại', width=9, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        tk.Entry(r2, textvariable=self.v_dir, bg=p['input_bg'], fg=p['text_primary'],
                 insertbackground=p['accent'], bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                 font=('Segoe UI', -10)).pack(side='left', fill='x', expand=True, ipady=4, padx=(0, 6))
        tk.Button(r2, text='📁', command=self._choose_dir, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=9, pady=4, cursor='hand2', font=('Segoe UI', -11)).pack(side='left')

        # 5-Tab Navigation Bar
        tbar = tk.Frame(right, bg=p['main_panel_bg'])
        tbar.pack(fill='x', pady=(2, 0))
        self._tab_lines = {}
        for tname in self.TABS:
            col = tk.Frame(tbar, bg=p['main_panel_bg'])
            col.pack(side='left', padx=(0, 12))
            b = tk.Button(col, text=tname, command=lambda n=tname: self._switch_tab(n),
                          bg=p['main_panel_bg'], fg=p['text_secondary'], bd=0, pady=5, cursor='hand2',
                          font=('Segoe UI Semibold', -11))
            b.pack()
            ln = tk.Frame(col, bg=p['main_panel_bg'], height=2)
            ln.pack(fill='x')
            self._tab_btns[tname] = b
            self._tab_lines[tname] = ln
        tk.Frame(right, bg=p['divider'], height=1).pack(fill='x', pady=(0, 8))

        # Stacked Tab Container
        self.tab_host = tk.Frame(right, bg=p['main_panel_bg'])
        self.tab_host.pack(fill='both', expand=True)
        for tname in self.TABS:
            fr = tk.Frame(self.tab_host, bg=p['main_panel_bg'])
            fr.place(relx=0, rely=0, relwidth=1, relheight=1)
            self._tab_frames[tname] = fr

        self._build_tab_video(self._tab_frames['Video'])
        self._build_tab_audio(self._tab_frames['Âm thanh'])
        self._build_tab_ai_upscale(self._tab_frames['AI nâng nét'])
        self._build_tab_advanced(self._tab_frames['Nâng cao'])
        self._build_tab_batch(self._tab_frames['Hàng loạt'])

    # =========================================================================
    # TAB 1: VIDEO (Visual Resolution Cards [Gốc | HD | Full HD | 2K | 4K | 8K])
    # =========================================================================
    def _build_tab_video(self, f):
        p = self.tm.colors
        tk.Label(f, text='Độ phân giải', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11)).pack(anchor='w', pady=(0, 6))

        cards_row = tk.Frame(f, bg=p['main_panel_bg'])
        cards_row.pack(fill='x', pady=(0, 6))
        for idx, (tk_key, sub_lbl, _s) in enumerate(AUM.RES_TIERS):
            cards_row.columnconfigure(idx, weight=1, uniform='rc')
            cd = tk.Frame(cards_row, bg=p['card_bg'], highlightbackground=p['border_primary'],
                          highlightthickness=1, cursor='hand2', pady=8)
            cd.grid(row=0, column=idx, sticky='nsew', padx=3)
            l_ic = tk.Label(cd, text='▣', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -12))
            l_ic.pack()
            l_nm = tk.Label(cd, text=tk_key, bg=p['card_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -10))
            l_nm.pack()
            l_sub = tk.Label(cd, text=sub_lbl, bg=p['card_bg'], fg=p['text_muted'], font=('Segoe UI', -8))
            l_sub.pack()
            l_chk = tk.Label(cd, text='✓', bg=p['accent'], fg=p['active_button_text'], font=('Segoe UI Bold', -8), padx=3)
            self._res_cards[tk_key] = (cd, l_ic, l_nm, l_sub, l_chk)
            for w in (cd, l_ic, l_nm, l_sub):
                w.bind('<Button-1>', lambda _e, k0=tk_key: self._select_res_tier(k0))

        # Live pixel dimensions readout + Aspect Ratio
        dim_r = tk.Frame(f, bg=p['main_panel_bg']); dim_r.pack(fill='x', pady=(2, 10))
        self.lbl_res_px = tk.Label(dim_r, text=f'{self._src_w} × {self._src_h} px  🔗',
                                   bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI Semibold', -10))
        self.lbl_res_px.pack(side='left')
        cb_ar = ttk.Combobox(dim_r, textvariable=self.v_aspect, values=['Auto', '9:16', '16:9', '1:1', '4:5', '3:4', '21:9'],
                             state='readonly', width=7)
        cb_ar.pack(side='right')
        cb_ar.bind('<<ComboboxSelected>>', lambda _e: self._select_res_tier(self.v_res_tier.get()))
        tk.Label(dim_r, text='Tỷ lệ:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='right', padx=(0, 6))

        # 2-Column row: Tốc độ khung hình | Codec
        fc_r = tk.Frame(f, bg=p['main_panel_bg']); fc_r.pack(fill='x', pady=(0, 10))
        fc_r.columnconfigure(0, weight=1); fc_r.columnconfigure(1, weight=1)
        c1 = tk.Frame(fc_r, bg=p['main_panel_bg']); c1.grid(row=0, column=0, sticky='ew', padx=(0, 8))
        tk.Label(c1, text='Tốc độ khung hình', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w', pady=(0, 3))
        cb_fps = ttk.Combobox(c1, textvariable=self.v_fps, values=[self._orig_fps_label, '24 FPS', '25 FPS', '30 FPS', '50 FPS', '60 FPS'], state='readonly')
        cb_fps.pack(fill='x')
        cb_fps.bind('<<ComboboxSelected>>', lambda _e: self._refresh_plan())

        c2 = tk.Frame(fc_r, bg=p['main_panel_bg']); c2.grid(row=0, column=1, sticky='ew', padx=(8, 0))
        tk.Label(c2, text='Codec', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(anchor='w', pady=(0, 3))
        cb_vc = ttk.Combobox(c2, textvariable=self.v_vcodec, values=['H.265 / HEVC', 'H.264 / AVC', 'AV1'], state='readonly')
        cb_vc.pack(fill='x')
        cb_vc.bind('<<ComboboxSelected>>', lambda _e: self._refresh_plan())

        # Highlighted Card: ✨ Nâng cấp hình ảnh (Phóng đại + Độ nét slider with mouse-wheel!)
        up_card = tk.Frame(f, bg=p['card_bg'], padx=12, pady=10,
                           highlightthickness=1, highlightbackground=p['border_primary'])
        up_card.pack(fill='x', pady=(0, 10))
        uh = tk.Frame(up_card, bg=p['card_bg']); uh.pack(fill='x', pady=(0, 6))
        tk.Label(uh, text='✨  Nâng cấp hình ảnh', bg=p['card_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        tk.Checkbutton(uh, text='Bật', variable=self.v_upscale_on, command=self._refresh_plan,
                       bg=p['card_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['card_bg'], bd=0, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

        ub = tk.Frame(up_card, bg=p['card_bg']); ub.pack(fill='x')
        tk.Label(ub, text='Phóng đại', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        cb_sc = ttk.Combobox(ub, textvariable=self.v_scale_mult, values=['Auto', '1x', '2x', '3x', '4x'], state='readonly', width=6)
        cb_sc.pack(side='left', padx=(0, 12))
        tk.Label(ub, text='Độ nét', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        self.lbl_sharp_val = tk.Label(ub, text='20%', width=4, bg=p['input_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -10))
        sc_sh = ttk.Scale(ub, from_=0, to=100, variable=self.v_sharpen, orient='horizontal',
                          command=lambda v: (self.lbl_sharp_val.config(text=f'{int(round(float(v)))}%'), self._schedule_prev_refresh()))
        sc_sh.pack(side='left', fill='x', expand=True, padx=(0, 6))
        self.lbl_sharp_val.pack(side='left')
        self._bind_wheel(sc_sh, self.v_sharpen, 0, 100, 2, 20, self.lbl_sharp_val, '{}%')

        # Encoder Row: Bộ mã hóa
        er = tk.Frame(f, bg=p['main_panel_bg']); er.pack(fill='x', pady=(2, 4))
        tk.Label(er, text='Bộ mã hóa', width=12, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left')
        cb_eng = ttk.Combobox(er, textvariable=self.v_engine, values=['Tự động', 'NVIDIA NVENC', 'Intel Quick Sync', 'AMD AMF', 'CPU Software'], state='readonly')
        cb_eng.pack(side='left', fill='x', expand=True)
        cb_eng.bind('<<ComboboxSelected>>', lambda _e: self._refresh_plan())

        self.lbl_enc_status = tk.Label(f, text='', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9), anchor='w')
        self.lbl_enc_status.pack(fill='x', pady=(4, 0))

    # =========================================================================
    # TAB 2: ÂM THANH (§15)
    # =========================================================================
    def _build_tab_audio(self, f):
        p = self.tm.colors
        for lbl, var, vals in [
            ('Chế độ âm thanh', self.v_audio_mode, ['Video kèm âm thanh', 'Chỉ xuất video', 'Chỉ xuất âm thanh']),
            ('Codec âm thanh', self.v_acodec, ['AAC', 'MP3', 'WAV', 'FLAC', 'Opus']),
            ('Bitrate (kbps)', self.v_abitrate, ['128', '192', '256', '320']),
            ('Sample Rate (Hz)', self.v_arate, ['44100', '48000']),
            ('Kênh âm thanh', self.v_achannels, ['Stereo', 'Mono']),
        ]:
            r = tk.Frame(f, bg=p['main_panel_bg']); r.pack(fill='x', pady=4)
            tk.Label(r, text=lbl, width=16, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            ttk.Combobox(r, textvariable=var, values=vals, state='readonly').pack(side='left', fill='x', expand=True)

        for txt, var in [
            ('Giới hạn âm thanh quá ngưỡng (Limiter)', self.v_limit),
            ('Chuẩn hóa âm lượng (Loudnorm)', self.v_norm),
            ('Tự giảm nhạc khi có giọng nói (Ducking)', self.v_duck),
            ('Loại bỏ tiếng gốc (chỉ giữ giọng lồng tiếng)', self.v_rm_orig),
        ]:
            tk.Checkbutton(f, text=txt, variable=var, bg=p['main_panel_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], activebackground=p['main_panel_bg'],
                           bd=0, cursor='hand2', font=('Segoe UI', -10)).pack(anchor='w', pady=3)

    # =========================================================================
    # TAB 3: AI NÂNG NÉT & MODEL MANAGER (§04, §05, §10)
    # =========================================================================
    def _build_tab_ai_upscale(self, f):
        p = self.tm.colors
        r0 = tk.Frame(f, bg=p['main_panel_bg']); r0.pack(fill='x', pady=(0, 6))
        tk.Label(r0, text='Model AI', width=12, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        m_names = [m['name'] for m in AUM.AI_UPSCALE_MODELS] + [s['name'] for s in AUM.CLASSIC_SCALERS]
        ttk.Combobox(r0, textvariable=self.v_ai_model, values=m_names, state='readonly').pack(side='left', fill='x', expand=True, padx=(0, 6))
        tk.Button(r0, text='Quản lý Model', command=self._open_ai_model_manager, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='left')

        r1 = tk.Frame(f, bg=p['main_panel_bg']); r1.pack(fill='x', pady=(0, 6))
        tk.Label(r1, text='Tile Size', width=12, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        ttk.Combobox(r1, textvariable=self.v_tile, values=['Auto', '64', '128', '256', '512'], state='readonly', width=10).pack(side='left', padx=(0, 12))
        tk.Label(r1, text='Scaler dự phòng:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 4))
        ttk.Combobox(r1, textvariable=self.v_scaler, values=['lanczos', 'spline', 'bicubic', 'bilinear'], state='readonly', width=10).pack(side='left')

        for lbl, var, def_v in [
            ('Độ sắc nét', self.v_sharpen, 20),
            ('Giảm nhiễu', self.v_denoise, 10),
            ('Tăng chi tiết', self.v_detail, 25),
            ('Cường độ AI', self.v_ai_strength, 75),
        ]:
            rs = tk.Frame(f, bg=p['main_panel_bg']); rs.pack(fill='x', pady=3)
            tk.Label(rs, text=lbl, width=12, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            vl = tk.Label(rs, text=f'{var.get()}%', width=5, bg=p['input_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -10))
            sc = ttk.Scale(rs, from_=0, to=100, variable=var, orient='horizontal',
                           command=lambda v, l0=vl: (l0.config(text=f'{int(round(float(v)))}%'), self._schedule_prev_refresh()))
            sc.pack(side='left', fill='x', expand=True, padx=(0, 6))
            vl.pack(side='left')
            self._bind_wheel(sc, var, 0, 100, 2, def_v, vl, '{}%')

        tk.Checkbutton(f, text='Ưu tiên giữ nguyên khuôn mặt gốc (không làm biến dạng danh tính)', variable=self.v_keep_face,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['main_panel_bg'], bd=0, font=('Segoe UI', -10)).pack(anchor='w', pady=(6, 2))
        tk.Checkbutton(f, text='Giữ màu sắc gốc của dự án (100% bảo toàn màu & LUT)', variable=self.v_keep_color,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['main_panel_bg'], bd=0, font=('Segoe UI', -10)).pack(anchor='w', pady=2)

    # =========================================================================
    # TAB 4: NÂNG CAO & CAPCUT EXPORT
    # =========================================================================
    def _build_tab_advanced(self, f):
        p = self.tm.colors
        for lbl, var, vals in [
            ('Chất lượng mã hóa', self.v_quality, ['Dung lượng thấp', 'Tiêu chuẩn', 'Cao', 'Rất cao', 'Tối đa']),
            ('Kiểm soát Bitrate', self.v_rate_mode, ['Auto', 'CRF', 'CQ', 'VBR', 'CBR']),
            ('Khớp khung hình', self.v_fit, ['Fit', 'Fill', 'Blur Background']),
        ]:
            r = tk.Frame(f, bg=p['main_panel_bg']); r.pack(fill='x', pady=4)
            tk.Label(r, text=lbl, width=16, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
            ttk.Combobox(r, textvariable=var, values=vals, state='readonly').pack(side='left', fill='x', expand=True)

        tk.Checkbutton(f, text='Faststart MP4 (tối ưu phát trực tuyến TikTok / YouTube / Reels)', variable=self.v_faststart,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['main_panel_bg'], bd=0, font=('Segoe UI', -10)).pack(anchor='w', pady=6)

        tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=8)
        tk.Button(f, text='📦 Xuất dự án CapCut Draft…', command=self._export_capcut,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(anchor='w')

    # =========================================================================
    # TAB 5: XUẤT HÀNG LOẠT
    # =========================================================================
    def _build_tab_batch(self, f):
        p = self.tm.colors
        tk.Label(f, text='Hàng đợi xuất hàng loạt (Batch Queue)', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11)).pack(anchor='w', pady=(0, 6))
        self.batch_lb = tk.Listbox(f, bg=p['input_bg'], fg=p['text_primary'], selectbackground=p['accent'],
                                   bd=0, highlightthickness=1, highlightbackground=p['border_primary'], font=('Segoe UI', -10))
        self.batch_lb.pack(fill='both', expand=True, pady=(0, 6))
        br = tk.Frame(f, bg=p['main_panel_bg']); br.pack(fill='x')
        tk.Button(br, text='+ Thêm cấu hình hiện tại', command=self._add_to_batch, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        tk.Button(br, text='Xóa mục chọn', command=self._remove_batch_sel, bg=p['card_bg'], fg=p['status_err'],
                  bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')

    # =========================================================================
    # FIXED FOOTER (Summary / Live Progress + [Đóng] [⬆ Xuất 8K])
    # =========================================================================
    def _build_footer(self):
        p = self.tm.colors
        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')
        foot = tk.Frame(self, bg=p['header_bg'], padx=16, pady=10)
        foot.pack(fill='x')

        left_f = tk.Frame(foot, bg=p['header_bg'])
        left_f.pack(side='left', fill='x', expand=True, padx=(0, 12))
        self.lbl_summary = tk.Label(left_f, text='ℹ  Đang tính cấu hình xuất…', bg=p['header_bg'],
                                    fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w')
        self.lbl_summary.pack(fill='x')
        self.pb = ttk.Progressbar(left_f, mode='determinate', maximum=100, value=0)
        self.pb_shown = False

        self.btn_box = tk.Frame(foot, bg=p['header_bg'])
        self.btn_box.pack(side='right')
        self._render_footer_buttons('idle')

    def _render_footer_buttons(self, st):
        p = self.tm.colors
        for w in self.btn_box.winfo_children():
            w.destroy()
        if st == 'idle':
            tk.Button(self.btn_box, text='Đóng', command=self._on_close, bg=p['card_bg'], fg=p['text_primary'],
                      bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 8))
            tier = self.v_res_tier.get()
            lbl = f'⬆  Xuất {tier}' if tier != 'Gốc' else '⬆  Xuất video'
            self.btn_export = tk.Button(self.btn_box, text=lbl, command=self._start_export,
                                        bg=p['accent'], fg=p['active_button_text'], activebackground=p['accent_hover'],
                                        bd=0, padx=20, pady=7, cursor='hand2', font=('Segoe UI Semibold', -11))
            self.btn_export.pack(side='left')
        elif st == 'running':
            tk.Button(self.btn_box, text='Hủy xuất', command=self._cancel_export, bg=p['status_err'], fg='#FFFFFF',
                      bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')
        else:
            op = (self.last_report or {}).get('dest') or (self.last_report or {}).get('output_path')
            if op:
                tk.Button(self.btn_box, text='Xem video', command=lambda p0=op: os.startfile(p0) if os.name == 'nt' else None,
                          bg=p['card_bg'], fg=p['accent'], bd=0, padx=12, pady=7, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 6))
                tk.Button(self.btn_box, text='Mở thư mục', command=lambda p0=op: subprocess.Popen(['explorer', '/select,', p0]) if os.name == 'nt' else None,
                          bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=7, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 6))
            tk.Button(self.btn_box, text='Xuất lại', command=lambda: (self._render_footer_buttons('idle'), self._refresh_plan()),
                      bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=7, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 6))
            tk.Button(self.btn_box, text='Đóng', command=self._on_close, bg=p['accent'], fg=p['active_button_text'],
                      bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')

    # =========================================================================
    # INTERACTIONS, PREVIEW COMPARE, MODEL MANAGER & EXPORT EXECUTION
    # =========================================================================
    def _bind_wheel(self, widget, var, lo, hi, step, default_v, lbl, fmt):
        def _wh(ev):
            d = 1 if ev.delta > 0 else -1
            mult = 5 if (ev.state & 0x0001) else 1
            nv = max(lo, min(hi, int(round(var.get() + d * step * mult))))
            var.set(nv)
            lbl.config(text=fmt.format(nv))
            self._schedule_prev_refresh()
            return 'break'

        def _dbl(_ev):
            var.set(default_v)
            lbl.config(text=fmt.format(default_v))
            self._schedule_prev_refresh()
            return 'break'

        widget.bind('<MouseWheel>', _wh)
        widget.bind('<Double-Button-1>', _dbl)
        lbl.bind('<MouseWheel>', _wh)
        lbl.bind('<Double-Button-1>', _dbl)

    def _switch_tab(self, name):
        self.active_tab = name
        p = self.tm.colors
        for tn, b in self._tab_btns.items():
            is_a = (tn == name)
            b.config(fg=p['accent'] if is_a else p['text_secondary'])
            self._tab_lines[tn].config(bg=p['accent'] if is_a else p['main_panel_bg'])
        self._tab_frames[name].tkraise()

    def _select_res_tier(self, tier_key):
        self.v_res_tier.set(tier_key)
        w, h = AUM.compute_target_resolution(tier_key, self._src_w, self._src_h, self.v_aspect.get())
        self.v_w.set(str(w)); self.v_h.set(str(h))
        if max(w, h) > 4096 and self.v_vcodec.get() == 'H.264 / AVC':
            self.v_vcodec.set('H.265 / HEVC')
        p = self.tm.colors
        for k, (cd, l_ic, l_nm, l_sub, l_chk) in self._res_cards.items():
            is_sel = (k == tier_key)
            cd.config(highlightbackground=p['accent'] if is_sel else p['border_primary'], highlightthickness=2 if is_sel else 1)
            l_nm.config(fg=p['accent'] if is_sel else p['text_primary'])
            l_ic.config(fg=p['accent'] if is_sel else p['text_secondary'])
            if is_sel:
                l_chk.place(relx=1.0, x=-4, y=4, anchor='ne')
            else:
                l_chk.place_forget()
        orient = 'dọc' if h > w else 'ngang'
        ar_s = '9:16' if h > w else '16:9'
        self.lbl_res_px.config(text=f'{w} × {h} px  🔗  ({orient} {ar_s})')
        self.lbl_ar_badge.config(text=ar_s)
        self.lbl_dims_flow.config(text=f'Nguồn  {self._src_w} × {self._src_h}   →   Đầu ra  {w} × {h}')
        if not self.running:
            self._render_footer_buttons('idle')
        self._refresh_plan()

    def _apply_auto_optimize(self):
        if self.v_auto_opt.get():
            self.v_engine.set('Tự động')
            self.v_vcodec.set('H.265 / HEVC')
            self.v_quality.set('Cao')
            self._refresh_plan()

    def _choose_dir(self):
        d = fd.askdirectory(initialdir=self.v_dir.get() or str(Path.home()), parent=self)
        if d:
            self.v_dir.set(d)

    def _set_preview_mode(self, mode):
        self._prev_mode = mode
        p = self.tm.colors
        for pm, b in self._pm_btns.items():
            is_a = (pm == mode)
            b.config(bg=p['accent'] if is_a else p['input_bg'], fg=p['active_button_text'] if is_a else p['text_secondary'])
        self._redraw_preview()

    def _on_split_drag(self, ev):
        if self._prev_mode != 'So sánh':
            return
        w = max(1, self.prev_cv.winfo_width())
        self._split_pos = max(0.05, min(0.95, ev.x / float(w)))
        self._redraw_preview()

    def _schedule_prev_refresh(self):
        if getattr(self, '_prev_tok', None):
            try:
                self.after_cancel(self._prev_tok)
            except Exception:
                pass
        self._prev_tok = self.after(120, self._recompute_enh_preview)

    def _recompute_enh_preview(self):
        self._prev_tok = None
        if self._prev_orig is None:
            return
        _, self._prev_enh = AUM.render_upscale_preview_pair(
            self._prev_orig, self.v_sharpen.get(), self.v_denoise.get(), self.v_detail.get(),
        )
        self._redraw_preview()

    def _load_preview_frame(self):
        """Extract 1 real frame from active video (or cached Player RGB) for instant Before/After compare (§13)."""
        disp_rgb = getattr(self.ui, '_cached_disp_rgb', None)
        if disp_rgb is not None:
            try:
                self._prev_orig = Image.fromarray(disp_rgb).convert('RGB')
                self._recompute_enh_preview()
                return
            except Exception:
                pass
        src = self.ui.m.get('file') or ''
        if not src or not Path(src).is_file():
            self._redraw_preview()
            return
        t_sec = max(0.0, float(getattr(self.ui, 'at', 0)) / 1000.0)

        def _work():
            try:
                p = subprocess.run(
                    ['ffmpeg', '-nostdin', '-v', 'error', '-ss', f'{t_sec:.3f}', '-i', src,
                     '-frames:v', '1', '-vf', 'scale=720:-2', '-f', 'image2pipe', '-vcodec', 'png', '-'],
                    capture_output=True, timeout=8, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                if p.returncode == 0 and p.stdout:
                    import io
                    im = Image.open(io.BytesIO(p.stdout)).convert('RGB')
                    self.ui.q.put(lambda img=im: self._set_loaded_preview(img))
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True).start()

    def _set_loaded_preview(self, img):
        if not self.winfo_exists():
            return
        self._prev_orig = img
        self._recompute_enh_preview()

    def _redraw_preview(self):
        cv = self.prev_cv
        cv.delete('all')
        cw, ch = max(40, cv.winfo_width()), max(40, cv.winfo_height())
        p = self.tm.colors
        if self._prev_orig is None:
            cv.create_text(cw // 2, ch // 2, text='Chưa có video để xem trước', fill=p['text_muted'], font=('Segoe UI', -11))
            return
        im_o = self._prev_orig
        im_e = self._prev_enh or im_o
        sc = min((cw - 16) / max(1, im_o.width), (ch - 16) / max(1, im_o.height))
        dw, dh = max(20, int(im_o.width * sc)), max(20, int(im_o.height * sc))
        r_o = im_o.resize((dw, dh), Image.LANCZOS)
        r_e = im_e.resize((dw, dh), Image.LANCZOS)
        if self._prev_mode == 'Gốc':
            comp = r_o
        elif self._prev_mode == 'Sau xử lý':
            comp = r_e
        else:
            comp = r_o.copy()
            split_x = max(1, min(dw - 1, int(dw * self._split_pos)))
            comp.paste(r_e.crop((split_x, 0, dw, dh)), (split_x, 0))
        self._prev_photo = ImageTk.PhotoImage(comp)
        ox, oy = (cw - dw) // 2, (ch - dh) // 2
        cv.create_image(ox, oy, anchor='nw', image=self._prev_photo)
        if self._prev_mode == 'So sánh':
            sx = ox + int(dw * self._split_pos)
            cv.create_line(sx, oy, sx, oy + dh, fill=p['accent'], width=2)
            cv.create_oval(sx - 6, oy + dh // 2 - 6, sx + 6, oy + dh // 2 + 6, fill=p['accent'], outline='#FFFFFF', width=1)

    def _open_ai_model_manager(self):
        p = self.tm.colors
        win = tk.Toplevel(self, bg=p['modal_bg'])
        win.title(f'{BM.APP_NAME} — Quản lý Model AI Upscale')
        win.geometry('680x480')
        win.transient(self)
        tk.Label(win, text='QUẢN LÝ MODEL AI NÂNG NÉT (Real-ESRGAN)', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w', padx=14, pady=(12, 4))
        st_lbl = tk.Label(win, text=f'Thư mục lưu: {AUM.MODELS_DIR}', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -9))
        st_lbl.pack(anchor='w', padx=14, pady=(0, 8))
        box = tk.Frame(win, bg=p['modal_bg']); box.pack(fill='both', expand=True, padx=14)

        def _ref():
            for w in box.winfo_children():
                w.destroy()
            for m in AUM.UPSCALE_MGR.list_status():
                cd = tk.Frame(box, bg=p['card_bg'], highlightbackground=p['border_primary'], highlightthickness=1)
                cd.pack(fill='x', pady=3)
                lf = tk.Frame(cd, bg=p['card_bg']); lf.pack(side='left', fill='x', expand=True, padx=10, pady=6)
                tk.Label(lf, text=f"{m['name']}  ({m['scale']}x • {m['disk_mb']} MB)", bg=p['card_bg'],
                         fg=p['text_primary'], font=('Segoe UI Semibold', -10)).pack(anchor='w')
                tk.Label(lf, text=f"{m['status']} • {m['purpose']} • {m['backend']}", bg=p['card_bg'],
                         fg=p['status_ok'] if m['installed'] else p['text_muted'], font=('Segoe UI', -9)).pack(anchor='w')
                rt = tk.Frame(cd, bg=p['card_bg']); rt.pack(side='right', padx=8)
                if not m['installed']:
                    def _dl(mid=m['id'], nm=m['name']):
                        st_lbl.config(text=f'Đang tải {nm}…')
                        def _w():
                            try:
                                AUM.UPSCALE_MGR.download_model(
                                    mid, on_progress=lambda pct, g, tot: self.ui.q.put(lambda: st_lbl.config(text=f'Đang tải {nm}: {pct}% ({g:.1f}/{tot:.1f} MB)') if win.winfo_exists() else None),
                                )
                                self.ui.q.put(lambda: (st_lbl.config(text=f'✓ Đã tải xong {nm}!'), _ref()) if win.winfo_exists() else None)
                            except Exception as exc:
                                self.ui.q.put(lambda e=str(exc): st_lbl.config(text=f'✖ Lỗi tải {nm}: {e[:110]}') if win.winfo_exists() else None)
                        threading.Thread(target=_w, daemon=True).start()
                    tk.Button(rt, text='Tải model', command=_dl, bg=p['accent'], fg=p['active_button_text'],
                              bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='left')
                else:
                    tk.Button(rt, text='Gỡ model', command=lambda mid=m['id']: (AUM.UPSCALE_MGR.remove_model(mid), _ref()),
                              bg=p['input_bg'], fg=p['status_err'], bd=0, padx=8, pady=4, cursor='hand2', font=('Segoe UI', -9)).pack(side='left')
        _ref()
        ft = tk.Frame(win, bg=p['modal_bg']); ft.pack(fill='x', padx=14, pady=10)
        tk.Button(ft, text='Mở thư mục', command=lambda: os.startfile(str(AUM.MODELS_DIR)) if os.name == 'nt' else None,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
        tk.Button(ft, text='Đóng', command=win.destroy, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2').pack(side='right')

    def _build_export_config(self):
        w = max(2, int(self.v_w.get() or self._src_w))
        h = max(2, int(self.v_h.get() or self._src_h))
        fps_l = 'Auto theo Timeline' if 'Gốc' in self.v_fps.get() else self.v_fps.get()
        eng_map = {'Tự động': 'AUTO'}
        eng_c = eng_map.get(self.v_engine.get(), self.v_engine.get())
        try:
            tile_i = int(str(self.v_tile.get()).split()[0])
        except Exception:
            tile_i = 512
        return EE.ExportConfig(
            filename=self.v_name.get().strip() or 'TunVN_Export',
            output_dir=self.v_dir.get() or str(Path.home() / 'Videos'),
            container=self.v_container.get(),
            vcodec=self.v_vcodec.get(),
            engine_choice=eng_c,
            width=w, height=h, fit_mode=self.v_fit.get(),
            fps_label=fps_l, quality=self.v_quality.get(),
            rate_mode=self.v_rate_mode.get(), crf=int(self.v_crf.get()),
            faststart=bool(self.v_faststart.get()),
            audio_mode=self.v_audio_mode.get(), acodec=self.v_acodec.get(),
            abitrate=str(self.v_abitrate.get() or '192'),
            arate=str(self.v_arate.get() or '48000'),
            achannels=self.v_achannels.get(),
            normalize_audio=bool(self.v_norm.get()), limit_audio=bool(self.v_limit.get()),
            duck_bgm=bool(self.v_duck.get()), remove_orig_audio=bool(self.v_rm_orig.get()),
            overwrite=True,
            upscale_enabled=bool(self.v_upscale_on.get()),
            upscale_model=self.v_ai_model.get(), upscale_scaler=self.v_scaler.get(),
            upscale_sharpen=int(self.v_sharpen.get()), upscale_denoise=int(self.v_denoise.get()),
            upscale_detail=int(self.v_detail.get()), upscale_tile=tile_i,
            preserve_face=bool(self.v_keep_face.get()), preserve_color=bool(self.v_keep_color.get()),
        )

    def _refresh_plan(self):
        if not self.ui.m.get('file'):
            self.lbl_summary.config(text='ℹ  Chưa mở video trên Timeline.')
            return
        cfg = self._build_export_config()
        plan = EE.plan_render(self.ui.m, cfg, self.probe)
        orient = 'dọc' if plan.target_h > plan.target_w else 'ngang'
        tier_s = self.v_res_tier.get()
        fps_s = f"{plan.target_fps:.0f} FPS"
        free_gb = 0.0
        try:
            free_gb = shutil.disk_usage(self.v_dir.get() or '.').free / (1024 ** 3)
        except Exception:
            pass
        self.lbl_summary.config(
            text=f"ℹ  {tier_s} {orient} • {plan.target_w}×{plan.target_h} • {fps_s} • {plan.encoder} • ~{plan.est_max_mb:.1f} MB • Ổ trống {free_gb:.1f} GB"
        )
        self.lbl_enc_status.config(text=f"✓ {plan.tier_name} ({plan.encoder}) — {plan.reason}")

    def _start_export(self):
        if self.running:
            return
        if not self.ui.m.get('file'):
            mb.showwarning(BM.APP_NAME, 'Hãy mở video trước khi xuất.', parent=self)
            return
        cfg = self._build_export_config()
        Path(cfg.output_dir).mkdir(parents=True, exist_ok=True)
        self.running = True
        self.last_report = None
        if not self.pb_shown:
            self.pb.pack(fill='x', pady=(4, 0))
            self.pb_shown = True
        self.pb['value'] = 0
        self._render_footer_buttons('running')
        self.lbl_summary.config(text=f'Đang chuẩn bị xuất {cfg.width}×{cfg.height}…')

        try:
            import tts_diagnostics as _TD
            _TD.release_ollama_vram_if_idle()
        except Exception:
            pass

        def _on_prog(pct, stage_txt, extra):
            self.ui.q.put(lambda: self._update_prog_ui(pct, stage_txt, extra or {}))

        def _on_done(rep):
            self.ui.q.put(lambda r=rep: self._on_export_done(r))

        def _on_err(err_msg, _detail=''):
            self.ui.q.put(lambda e=err_msg: self._on_export_err(e))

        self.runner = EE.ExportJobRunner(deepcopy(self.ui.m), cfg, self.probe, on_progress=_on_prog, on_done=_on_done, on_error=_on_err)
        threading.Thread(target=self.runner.run_sync, daemon=True).start()

    def _update_prog_ui(self, pct, stage_txt, extra):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct
        fps_s = extra.get('fps', '—')
        spd_s = extra.get('speed', '—')
        el_s = float(extra.get('elapsed_s', 0.0) or 0.0)
        self.lbl_summary.config(text=f"{stage_txt} • {pct:.1f}% • {fps_s} FPS ({spd_s}) • {el_s:.1f}s")

    def _on_export_done(self, rep):
        self.running = False
        self.last_report = rep
        if not self.winfo_exists():
            return
        self.pb['value'] = 100
        sz = rep.get('size_mb', 0.0)
        el = rep.get('total_s', 0.0)
        nm = rep.get('filename') or Path(rep.get('dest', '')).name
        self.lbl_summary.config(text=f"✓ XUẤT VIDEO THÀNH CÔNG • {nm} ({sz:.1f} MB trong {el:.1f}s)")
        self._render_footer_buttons('done')

    def _on_export_err(self, err_msg):
        self.running = False
        if not self.winfo_exists():
            return
        self.lbl_summary.config(text=f'✖ Lỗi xuất: {err_msg[:130]}')
        self._render_footer_buttons('idle')
        mb.showerror(f'{BM.APP_NAME} — Xuất video', err_msg, parent=self)

    def _cancel_export(self):
        if self.runner:
            self.runner.cancel()
        self.running = False
        self._render_footer_buttons('idle')
        self.lbl_summary.config(text='Đã hủy xuất video.')

    def _export_capcut(self):
        if not self.ui.m.get('file'):
            mb.showwarning(BM.APP_NAME, 'Hãy mở video trước khi xuất dự án CapCut.', parent=self)
            return
        d = fd.askdirectory(title='Chọn thư mục xuất dự án CapCut', parent=self)
        if not d:
            return
        try:
            out = EE.export_capcut_package(self.ui.m, d)
            mb.showinfo(BM.APP_NAME, f'✓ Đã xuất {len(out)} tệp gói CapCut tại:\n{d}', parent=self)
        except Exception as exc:
            mb.showerror(BM.APP_NAME, f'Lỗi xuất CapCut:\n{exc}', parent=self)

    def _add_to_batch(self):
        cfg = self._build_export_config()
        self.batch_items.append(cfg)
        self.batch_lb.insert('end', f"{cfg.filename}.{cfg.container.lower()}  •  {cfg.width}×{cfg.height}  •  {cfg.vcodec}")

    def _remove_batch_sel(self):
        sel = self.batch_lb.curselection()
        if sel:
            idx = sel[0]
            self.batch_lb.delete(idx)
            self.batch_items.pop(idx)

    def _on_theme_change(self, _colors=None):
        if self.winfo_exists():
            self._select_res_tier(self.v_res_tier.get())

    def _on_close(self):
        if self.running:
            if not mb.askyesno(BM.APP_NAME, 'Đang xuất video. Bạn có muốn hủy và đóng cửa sổ?', parent=self):
                return
            self._cancel_export()
        self.destroy()
