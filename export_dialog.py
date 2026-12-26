"""DM Tool • Smart Export Dialog — 5-Tab Theme-synced Export Window wired to export_engine.py."""
from copy import deepcopy
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk

import export_engine as EE
import header as HDR
import media_library as ML
import studio_core as C
import themes


class SmartExportDialog(tk.Toplevel):
    """Centered 780x760 resizable 5-Tab Smart Export Window synced with ThemeManager."""

    TABS = (
        'Video & Âm thanh',
        'Phần cứng & Engine',
        'Phụ đề & Vùng xuất',
        'Xuất hàng loạt',
        'Dự án CapCut',
    )

    def __init__(self, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title('DM Tool • Xuất Video')
        self.transient(ui.r)
        self._bg_role = 'modal_bg'
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)

        # Clamp dialog size cleanly for 1366x768 & high-DPI screens
        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(800, sw - 40), min(760, sh - 70)
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(680, 580)

        self.probe = getattr(ui, '_export_probe', None)
        if self.probe is None:
            self.probe = EE.HardwareEncoderProbe()
            ui._export_probe = self.probe
        self.probe.probe()

        self.runner = None
        self.running = False
        self.last_report = None
        self.last_error = ''
        self.active_tab = self.TABS[0]
        self.batch_items = []
        self._tab_btns = {}
        self._tab_frames = {}
        self._preset_btns = {}
        cw, ch = C.canvas_dims(ui.m) if ui.m.get('file') else (int(ui.canvas_cfg.get('w', 1920)), int(ui.canvas_cfg.get('h', 1080)))
        self._aspect_ratio = cw / max(1, ch)

        self._init_vars()
        self._build_top_header()
        self._build_file_bar()
        self._build_quick_presets()
        self._build_tab_bar()
        self._build_bottom_fixed()
        self._build_tab_bodies()
        self._switch_tab(self.TABS[0])
        self._refresh_plan()

        self.tm.subscribe(self._on_theme_change, owner=self)
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _init_vars(self):
        m = self.ui.m
        base_stem = self.ui.project_name if self.ui.project_name and self.ui.project_name != 'Untitled Project' else (Path(m['file']).stem if m.get('file') else 'DM_Export')
        default_dir = str(Path(m['file']).parent) if m.get('file') else str(Path.home() / 'Videos')

        self.v_name = tk.StringVar(value=base_stem + '_DM')
        self.v_dir = tk.StringVar(value=default_dir)
        self.v_container = tk.StringVar(value='MP4')
        cw, ch = C.canvas_dims(m) if m.get('file') else (int(self.ui.canvas_cfg.get('w', 1920)), int(self.ui.canvas_cfg.get('h', 1080)))
        fit_init = {'fit': 'Fit', 'fill': 'Fill', 'blur_bg': 'Blur Background'}.get(m.get('canvas_fit', 'fit'), 'Fit')
        self.v_res_preset = tk.StringVar(value='Giữ nguyên theo Timeline')
        self.v_w = tk.StringVar(value=str(cw))
        self.v_h = tk.StringVar(value=str(ch))
        self.v_lock_ar = tk.BooleanVar(value=True)
        self.v_fit = tk.StringVar(value=fit_init)
        self.v_fps = tk.StringVar(value='Auto theo Timeline')
        self.v_fps_mode = tk.StringVar(value='CFR')
        self.v_vcodec = tk.StringVar(value='H.264 / AVC')
        self.v_quality = tk.StringVar(value='Khuyến nghị')
        self.v_rate_mode = tk.StringVar(value='Auto')
        self.v_crf = tk.IntVar(value=19)
        self.v_bitrate = tk.StringVar(value='Tự động')
        self.v_target_mb = tk.StringVar(value='0')
        self.v_color = tk.StringVar(value='Giữ theo Timeline')
        self.v_bitdepth = tk.StringVar(value='8-bit')
        self.v_faststart = tk.BooleanVar(value=True)

        self.v_audio_mode = tk.StringVar(value='Video kèm âm thanh')
        self.v_acodec = tk.StringVar(value='AAC')
        self.v_abitrate = tk.StringVar(value='192')
        self.v_arate = tk.StringVar(value='48000')
        self.v_achannels = tk.StringVar(value='Stereo')
        self.v_norm = tk.BooleanVar(value=False)
        self.v_limit = tk.BooleanVar(value=True)
        self.v_duck = tk.BooleanVar(value=False)
        self.v_rm_orig = tk.BooleanVar(value=False)

        self.v_engine = tk.StringVar(value='AUTO')
        self.v_priority = tk.StringVar(value='Cân bằng')

        self.v_sub_s1 = tk.BooleanVar(value=False)
        self.v_sub_s2 = tk.BooleanVar(value=True)
        self.v_sub_t1 = tk.BooleanVar(value=True)
        self.v_sub_method = tk.StringVar(value='Ghi cứng vào video')
        self.v_range_mode = tk.StringVar(value='Toàn bộ Timeline')
        self.v_in_ms = tk.IntVar(value=0)
        self.v_out_ms = tk.IntVar(value=m.get('dur', 0))

        self.layer_vars = {}
        hidden = set(m.get('hidden', []))
        for k, nm in C.TRACKS.items():
            self.layer_vars[k] = tk.BooleanVar(value=(k not in hidden))

        self.v_auto_upload = tk.BooleanVar(value=False)
        self.v_batch_pattern = tk.StringVar(value='DM_{n}')

        for var in (self.v_container, self.v_vcodec, self.v_engine, self.v_quality, self.v_fps,
                    self.v_audio_mode, self.v_acodec, self.v_abitrate, self.v_sub_s1, self.v_sub_s2,
                    self.v_sub_t1, self.v_sub_method, self.v_range_mode, self.v_rm_orig, self.v_norm, self.v_w, self.v_h):
            var.trace_add('write', lambda *_: self._refresh_plan())

    def _on_theme_change(self, _c=None):
        self._style_tabs()

    # ---------- TOP HEADER ----------
    def _build_top_header(self):
        p = self.tm.colors
        top = tk.Frame(self, bg=p['header_bg'], padx=14, pady=9)
        self.tm.register(top, bg='header_bg')
        top.pack(fill='x')

        ic = self.ui.header.ic if hasattr(self.ui, 'header') else HDR.HeaderIcons(self)
        logo = tk.Label(top, image=ic.logo(22), bg=p['header_bg'])
        logo._img = ic.logo(22)
        self.tm.register(logo, bg='header_bg')
        logo.pack(side='left', padx=(0, 8))

        t1 = tk.Label(top, text='DM Tool  •  Xuất Video', bg=p['header_bg'], fg=p['text_primary'],
                      font=('Segoe UI Semibold', -14))
        self.tm.register(t1, bg='header_bg', fg='text_primary')
        t1.pack(side='left')

        self.enc_pill = tk.Label(top, text='AUTO', bg=p['accent_bg'], fg=p['accent'],
                                 font=('Segoe UI Semibold', -10), padx=8, pady=2)
        self.tm.register(self.enc_pill, bg='accent_bg', fg='accent')
        self.enc_pill.pack(side='left', padx=(12, 0))

        btn_auto = tk.Button(
            top, text='AUTO Tối ưu', command=self._apply_auto,
            bg=p['accent'], fg=p['active_button_text'],
            activebackground=p['accent_hover'], activeforeground=p['active_button_text'],
            bd=0, relief='flat', padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10),
        )
        self.tm.register(btn_auto, bg='accent', fg='active_button_text',
                         activebackground='accent_hover', activeforeground='active_button_text')
        btn_auto.pack(side='right')

    # ---------- FILE BAR ----------
    def _build_file_bar(self):
        p = self.tm.colors
        bar = tk.Frame(self, bg=p['secondary_panel_bg'], padx=14, pady=8)
        self.tm.register(bar, bg='secondary_panel_bg')
        bar.pack(fill='x')

        r1 = tk.Frame(bar, bg=p['secondary_panel_bg'])
        self.tm.register(r1, bg='secondary_panel_bg')
        r1.pack(fill='x', pady=2)
        l1 = tk.Label(r1, text='Tên video:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11))
        self.tm.register(l1, bg='secondary_panel_bg', fg='text_secondary')
        l1.pack(side='left')
        e1 = tk.Entry(r1, textvariable=self.v_name, bg=p['input_bg'], fg=p['text_primary'],
                      insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                      highlightbackground=p['input_border'], highlightcolor=p['focus_border'])
        self.tm.register(e1, bg='input_bg', fg='text_primary', insertbackground='text_primary',
                         highlightbackground='input_border', highlightcolor='focus_border')
        e1.pack(side='left', fill='x', expand=True, padx=(0, 8), ipady=3)

        l3 = tk.Label(r1, text='Định dạng:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11))
        self.tm.register(l3, bg='secondary_panel_bg', fg='text_secondary')
        l3.pack(side='left', padx=(0, 4))
        ttk.Combobox(r1, textvariable=self.v_container, values=list(EE.CONTAINERS), state='readonly', width=8).pack(side='left')

        r2 = tk.Frame(bar, bg=p['secondary_panel_bg'])
        self.tm.register(r2, bg='secondary_panel_bg')
        r2.pack(fill='x', pady=(4, 0))
        l2 = tk.Label(r2, text='Lưu tại:', width=10, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11))
        self.tm.register(l2, bg='secondary_panel_bg', fg='text_secondary')
        l2.pack(side='left')
        e2 = tk.Entry(r2, textvariable=self.v_dir, bg=p['input_bg'], fg=p['text_primary'],
                      insertbackground=p['text_primary'], bd=0, highlightthickness=1,
                      highlightbackground=p['input_border'], highlightcolor=p['focus_border'])
        self.tm.register(e2, bg='input_bg', fg='text_primary', insertbackground='text_primary',
                         highlightbackground='input_border', highlightcolor='focus_border')
        e2.pack(side='left', fill='x', expand=True, padx=(0, 8), ipady=3)

        b_dir = tk.Button(r2, text='Chọn thư mục', command=self._pick_dir,
                          bg=p['card_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
                          bd=0, relief='flat', padx=10, pady=4, cursor='hand2', font=('Segoe UI', -10))
        self.tm.register(b_dir, bg='card_bg', fg='text_primary', activebackground='hover_bg')
        b_dir.pack(side='left')

    # ---------- QUICK PRESETS ----------
    def _build_quick_presets(self):
        p = self.tm.colors
        row = tk.Frame(self, bg=p['modal_bg'], padx=14, pady=5)
        self.tm.register(row, bg='modal_bg')
        row.pack(fill='x')
        lbl = tk.Label(row, text='Preset nhanh:', bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.tm.register(lbl, bg='modal_bg', fg='text_muted')
        lbl.pack(side='left', padx=(0, 6))
        for nm in ('TikTok', 'Reels', 'Shorts', 'YouTube', 'Chất lượng cao', 'Dung lượng thấp'):
            b = tk.Button(row, text=nm, command=lambda n=nm: self._apply_quick_preset(n),
                          bg=p['card_bg'], fg=p['text_secondary'], activebackground=p['hover_bg'],
                          bd=0, relief='flat', padx=8, pady=3, cursor='hand2', font=('Segoe UI', -10))
            self.tm.register(b, bg='card_bg', fg='text_secondary', activebackground='hover_bg')
            b.pack(side='left', padx=2)
            self._preset_btns[nm] = b

    # ---------- 5 TABS BAR ----------
    def _build_tab_bar(self):
        p = self.tm.colors
        bar = tk.Frame(self, bg=p['secondary_panel_bg'], padx=14)
        self.tm.register(bar, bg='secondary_panel_bg')
        bar.pack(fill='x')
        for t in self.TABS:
            b = tk.Button(bar, text=t, command=lambda nm=t: self._switch_tab(nm),
                          bd=0, relief='flat', padx=11, pady=6, cursor='hand2', font=('Segoe UI Semibold', -11))
            b.pack(side='left', padx=(0, 2))
            self._tab_btns[t] = b

        self.tab_host = tk.Frame(self, bg=p['modal_bg'], padx=14, pady=8)
        self.tm.register(self.tab_host, bg='modal_bg')
        self.tab_host.pack(fill='both', expand=True)

    def _style_tabs(self):
        for t, b in self._tab_btns.items():
            if t == self.active_tab:
                self.tm.rebind(b, bg='accent', fg='active_button_text',
                               activebackground='accent_hover', activeforeground='active_button_text')
            else:
                self.tm.rebind(b, bg='secondary_panel_bg', fg='text_secondary',
                               activebackground='hover_bg', activeforeground='text_primary')

    def _switch_tab(self, name):
        self.active_tab = name
        self._style_tabs()
        for t, fr in self._tab_frames.items():
            if t == name:
                fr.pack(fill='both', expand=True)
            else:
                fr.pack_forget()

    # ---------- TAB BODIES ----------
    def _build_tab_bodies(self):
        self._tab_frames['Video & Âm thanh'] = self._build_tab_video_audio()
        self._tab_frames['Phần cứng & Engine'] = self._build_tab_hw_engine()
        self._tab_frames['Phụ đề & Vùng xuất'] = self._build_tab_subs_range()
        self._tab_frames['Xuất hàng loạt'] = self._build_tab_batch()
        self._tab_frames['Dự án CapCut'] = self._build_tab_capcut()

    def _card(self, parent, title):
        p = self.tm.colors
        c = tk.Frame(parent, bg=p['card_bg'], padx=10, pady=8,
                     highlightthickness=1, highlightbackground=p['border_secondary'])
        self.tm.register(c, bg='card_bg', highlightbackground='border_secondary')
        c.pack(fill='x', pady=(0, 8))
        l = tk.Label(c, text=title, bg=p['card_bg'], fg=p['accent'], font=('Segoe UI Semibold', -11))
        self.tm.register(l, bg='card_bg', fg='accent')
        l.pack(anchor='w', pady=(0, 5))
        return c

    def _row_combo(self, parent, lbl_txt, var, vals, w=20):
        p = self.tm.colors
        r = tk.Frame(parent, bg=p['card_bg'])
        self.tm.register(r, bg='card_bg')
        r.pack(fill='x', pady=2)
        l = tk.Label(r, text=lbl_txt, width=16, anchor='w', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10))
        self.tm.register(l, bg='card_bg', fg='text_secondary')
        l.pack(side='left')
        cb = ttk.Combobox(r, textvariable=var, values=vals, state='readonly', width=w)
        cb.pack(side='left', fill='x', expand=True)
        return cb

    def _build_tab_video_audio(self):
        p = self.tm.colors
        fr = tk.Frame(self.tab_host, bg=p['modal_bg'])
        self.tm.register(fr, bg='modal_bg')

        cols = tk.Frame(fr, bg=p['modal_bg'])
        self.tm.register(cols, bg='modal_bg')
        cols.pack(fill='both', expand=True)
        cols.columnconfigure(0, weight=1)
        cols.columnconfigure(1, weight=1)

        left = tk.Frame(cols, bg=p['modal_bg'])
        right = tk.Frame(cols, bg=p['modal_bg'])
        self.tm.register(left, bg='modal_bg'); self.tm.register(right, bg='modal_bg')
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        right.grid(row=0, column=1, sticky='nsew', padx=(6, 0))

        # Video Card
        cv = self._card(left, 'Cấu hình Video')
        cb_res = self._row_combo(cv, 'Độ phân giải:', self.v_res_preset, [x[0] for x in EE.RESOLUTION_PRESETS])
        cb_res.bind('<<ComboboxSelected>>', self._on_res_preset)

        wh = tk.Frame(cv, bg=p['card_bg'])
        self.tm.register(wh, bg='card_bg'); wh.pack(fill='x', pady=2)
        tk.Label(wh, text='Rộng × Cao:', width=16, anchor='w', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        tk.Entry(wh, textvariable=self.v_w, width=7, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', ipady=2)
        tk.Label(wh, text=' × ', bg=p['card_bg'], fg=p['text_muted']).pack(side='left')
        tk.Entry(wh, textvariable=self.v_h, width=7, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', ipady=2)
        tk.Checkbutton(wh, text='Khóa tỷ lệ', variable=self.v_lock_ar, bg=p['card_bg'], fg=p['text_secondary'],
                       selectcolor=p['input_bg'], font=('Segoe UI', -10)).pack(side='left', padx=6)

        self._row_combo(cv, 'Khung hình:', self.v_fit, list(EE.FIT_MODES))
        self._row_combo(cv, 'FPS:', self.v_fps, ['Auto theo Timeline', 'Theo video nguồn', '23.976 FPS', '24 FPS', '25 FPS', '29.97 FPS', '30 FPS', '48 FPS', '50 FPS', '59.94 FPS', '60 FPS'])
        self._row_combo(cv, 'Codec Video:', self.v_vcodec, list(EE.VIDEO_CODECS))
        self._row_combo(cv, 'Chất lượng:', self.v_quality, list(EE.QUALITY_PRESETS))
        self._row_combo(cv, 'Kiểm soát Bitrate:', self.v_rate_mode, list(EE.RATE_MODES))
        self._row_combo(cv, 'Màu sắc:', self.v_color, list(EE.COLOR_MODES))

        lim = tk.Frame(cv, bg=p['card_bg']); self.tm.register(lim, bg='card_bg'); lim.pack(fill='x', pady=2)
        tk.Label(lim, text='Giới hạn MB (0=tắt):', width=16, anchor='w', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        tk.Entry(lim, textvariable=self.v_target_mb, width=8, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', ipady=2)
        tk.Checkbutton(lim, text='Fast Start (MP4)', variable=self.v_faststart, bg=p['card_bg'], fg=p['text_secondary'],
                       selectcolor=p['input_bg'], font=('Segoe UI', -10)).pack(side='right')

        # Audio Card
        ca = self._card(right, 'Cấu hình Âm thanh')
        self._row_combo(ca, 'Chế độ xuất:', self.v_audio_mode, ['Video kèm âm thanh', 'Chỉ xuất video', 'Chỉ xuất âm thanh'])
        self._row_combo(ca, 'Codec âm thanh:', self.v_acodec, list(EE.AUDIO_CODECS))
        self._row_combo(ca, 'Bitrate (kbps):', self.v_abitrate, ['96', '128', '160', '192', '256', '320'])
        self._row_combo(ca, 'Sample Rate:', self.v_arate, ['44100', '48000', '96000', 'Giữ nguyên'])
        self._row_combo(ca, 'Kênh:', self.v_achannels, ['Mono', 'Stereo', '5.1'])
        for txt, var in (
            ('Chuẩn hóa âm lượng', self.v_norm),
            ('Giới hạn âm thanh quá ngưỡng (Limiter)', self.v_limit),
            ('Giảm nhạc nền khi có giọng nói', self.v_duck),
            ('Loại bỏ âm thanh gốc (A2)', self.v_rm_orig),
        ):
            tk.Checkbutton(ca, text=txt, variable=var, bg=p['card_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], font=('Segoe UI', -10)).pack(anchor='w', pady=1)

        # Live Size & Estimate Card
        ce = self._card(right, 'Dự kiến đầu ra & Dung lượng')
        self.est_lbl = tk.Label(ce, text='Đang tính toán…', bg=p['card_bg'], fg=p['text_secondary'],
                                justify='left', anchor='w', font=('Segoe UI', -10))
        self.tm.register(self.est_lbl, bg='card_bg', fg='text_secondary')
        self.est_lbl.pack(fill='x')
        return fr

    def _build_tab_hw_engine(self):
        p = self.tm.colors
        fr = tk.Frame(self.tab_host, bg=p['modal_bg'])
        self.tm.register(fr, bg='modal_bg')

        ch = self._card(fr, 'Thông tin phần cứng thực tế (đã xác minh)')
        hw = self.probe
        enc_list = ', '.join(sorted(hw.verified_encoders)) or 'Không phát hiện'
        info_txt = (
            f"CPU: {hw.cpu_name}  ({hw.cpu_threads} luồng)\n"
            f"RAM: {hw.ram_total_gb:.1f} GB   •   FFmpeg: {hw.ffmpeg_ver}\n"
            f"GPU: {hw.gpu_name}  ({hw.vram_mb} MiB VRAM · Driver {hw.driver})\n"
            f"Encoder đã test chạy thật: {enc_list}"
        )
        hl = tk.Label(ch, text=info_txt, bg=p['card_bg'], fg=p['text_primary'], justify='left', anchor='w', font=('Consolas', -10))
        self.tm.register(hl, bg='card_bg', fg='text_primary')
        hl.pack(fill='x')

        ce = self._card(fr, 'Bộ mã hóa & Adaptive 5-Tier Rendering Engine')
        self._row_combo(ce, 'Engine mã hóa:', self.v_engine, hw.available_engine_choices())
        self._row_combo(ce, 'Ưu tiên tài nguyên:', self.v_priority, ['Ưu tiên tốc độ', 'Cân bằng', 'Ưu tiên mượt'])

        self.plan_lbl = tk.Label(ce, text='', bg=p['input_bg'], fg=p['text_primary'], justify='left', anchor='w',
                                 padx=10, pady=8, font=('Segoe UI', -11))
        self.tm.register(self.plan_lbl, bg='input_bg', fg='text_primary')
        self.plan_lbl.pack(fill='x', pady=(8, 2))
        return fr

    def _build_tab_subs_range(self):
        p = self.tm.colors
        fr = tk.Frame(self.tab_host, bg=p['modal_bg'])
        self.tm.register(fr, bg='modal_bg')

        cs = self._card(fr, 'Phụ đề & Văn bản')
        r1 = tk.Frame(cs, bg=p['card_bg']); self.tm.register(r1, bg='card_bg'); r1.pack(fill='x')
        for txt, var in (('Phụ đề gốc (S1)', self.v_sub_s1), ('Phụ đề dịch (S2)', self.v_sub_s2), ('Văn bản (T1)', self.v_sub_t1)):
            tk.Checkbutton(r1, text=txt, variable=var, bg=p['card_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], font=('Segoe UI', -10)).pack(side='left', padx=(0, 12))
        self._row_combo(cs, 'Phương thức xuất:', self.v_sub_method, ['Ghi cứng vào video', 'Xuất SRT riêng', 'Xuất ASS riêng', 'Không xuất'])

        cr = self._card(fr, 'Vùng xuất Video (In / Out)')
        self._row_combo(cr, 'Phạm vi xuất:', self.v_range_mode, ['Toàn bộ Timeline', 'Từ In đến Out', 'Khoảng thời gian tùy chỉnh'])
        rr = tk.Frame(cr, bg=p['card_bg']); self.tm.register(rr, bg='card_bg'); rr.pack(fill='x', pady=4)
        tk.Label(rr, text='Bắt đầu (ms):', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        tk.Spinbox(rr, from_=0, to=max(1, self.ui.m.get('dur', 0)), textvariable=self.v_in_ms, width=9, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=4)
        tk.Label(rr, text='Kết thúc (ms):', bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(8, 0))
        tk.Spinbox(rr, from_=0, to=max(1, self.ui.m.get('dur', 0)), textvariable=self.v_out_ms, width=9, bg=p['input_bg'], fg=p['text_primary'], bd=0).pack(side='left', padx=4)
        tk.Button(rr, text='Đặt In = Playhead', command=lambda: (self.v_range_mode.set('Từ In đến Out'), self.v_in_ms.set(self.ui.at)),
                  bg=p['input_bg'], fg=p['text_primary'], bd=0, padx=6, pady=2, font=('Segoe UI', -9)).pack(side='left', padx=4)
        tk.Button(rr, text='Đặt Out = Playhead', command=lambda: (self.v_range_mode.set('Từ In đến Out'), self.v_out_ms.set(self.ui.at)),
                  bg=p['input_bg'], fg=p['text_primary'], bd=0, padx=6, pady=2, font=('Segoe UI', -9)).pack(side='left', padx=2)

        cl = self._card(fr, 'Lớp hiển thị khi xuất (không làm thay đổi Timeline)')
        grid = tk.Frame(cl, bg=p['card_bg']); self.tm.register(grid, bg='card_bg'); grid.pack(fill='x')
        for idx, (k, nm) in enumerate(C.TRACKS.items()):
            tk.Checkbutton(grid, text=f'{k} {nm}', variable=self.layer_vars[k], bg=p['card_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], font=('Segoe UI', -10)).grid(row=idx // 4, column=idx % 4, sticky='w', padx=6, pady=1)
        return fr

    def _build_tab_batch(self):
        p = self.tm.colors
        fr = tk.Frame(self.tab_host, bg=p['modal_bg'])
        self.tm.register(fr, bg='modal_bg')

        c = self._card(fr, 'Hàng đợi xuất hàng loạt (tuần tự an toàn)')
        ctrl = tk.Frame(c, bg=p['card_bg']); self.tm.register(ctrl, bg='card_bg'); ctrl.pack(fill='x', pady=(0, 6))
        for txt, fn in (
            ('+ Timeline hiện tại', self._batch_add_current),
            ('+ Thêm video', self._batch_add_files),
            ('Xóa mục', self._batch_remove),
            ('Chạy hàng đợi', self._batch_run),
        ):
            b = tk.Button(ctrl, text=txt, command=fn, bg=p['accent'] if txt == 'Chạy hàng đợi' else p['input_bg'],
                          fg=p['active_button_text'] if txt == 'Chạy hàng đợi' else p['text_primary'],
                          bd=0, relief='flat', padx=8, pady=4, cursor='hand2', font=('Segoe UI', -10, 'bold' if txt == 'Chạy hàng đợi' else 'normal'))
            b.pack(side='left', padx=3)

        self.batch_lb = tk.Listbox(c, height=11, bg=p['input_bg'], fg=p['text_primary'],
                                   selectbackground=p['accent'], selectforeground=p['active_button_text'], bd=0)
        self.tm.register(self.batch_lb, bg='input_bg', fg='text_primary', selectbackground='accent', selectforeground='active_button_text')
        self.batch_lb.pack(fill='both', expand=True)
        return fr

    def _build_tab_capcut(self):
        p = self.tm.colors
        fr = tk.Frame(self.tab_host, bg=p['modal_bg'])
        self.tm.register(fr, bg='modal_bg')

        c = self._card(fr, 'Xuất gói tài nguyên tương thích CapCut')
        tk.Label(
            c,
            text='Xuất cấu trúc thư mục rõ ràng (media/, audio/, subtitles/ SRT+ASS, timeline_manifest.json)\n'
                 'để nhập tiếp vào CapCut mà không tạo file dự án giả và không ghi đè dự án CapCut đang có.',
            bg=p['card_bg'], fg=p['text_secondary'], justify='left', anchor='w', font=('Segoe UI', -10),
        ).pack(anchor='w', pady=(0, 8))
        self.v_cc_vid = tk.BooleanVar(value=True)
        self.v_cc_aud = tk.BooleanVar(value=True)
        self.v_cc_sub = tk.BooleanVar(value=True)
        for txt, var in (('Xuất video nguồn', self.v_cc_vid), ('Xuất âm thanh & giọng lồng tiếng AI', self.v_cc_aud), ('Xuất phụ đề SRT & ASS + mốc thời gian', self.v_cc_sub)):
            tk.Checkbutton(c, text=txt, variable=var, bg=p['card_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], font=('Segoe UI', -10)).pack(anchor='w', pady=2)
        tk.Button(c, text='Xuất gói tài nguyên CapCut…', command=self._do_capcut_export,
                  bg=p['accent'], fg=p['active_button_text'], bd=0, relief='flat', padx=14, pady=6,
                  cursor='hand2', font=('Segoe UI Semibold', -11)).pack(anchor='w', pady=(10, 2))
        return fr

    # ---------- FIXED BOTTOM PROGRESS & CONTROLS ----------
    def _build_bottom_fixed(self):
        p = self.tm.colors
        bot = tk.Frame(self, bg=p['secondary_panel_bg'], padx=14, pady=10,
                       highlightthickness=1, highlightbackground=p['border_secondary'])
        self.tm.register(bot, bg='secondary_panel_bg', highlightbackground='border_secondary')
        bot.pack(side='bottom', fill='x')

        # Auto upload toggle (disabled by default)
        up = tk.Frame(bot, bg=p['secondary_panel_bg']); self.tm.register(up, bg='secondary_panel_bg'); up.pack(fill='x', pady=(0, 6))
        tk.Checkbutton(up, text='Tự động tải lên sau khi xuất (chưa kết nối kênh ngoài — mặc định tắt)',
                       variable=self.v_auto_upload, state='disabled',
                       bg=p['secondary_panel_bg'], fg=p['text_muted'], selectcolor=p['input_bg'], font=('Segoe UI', -10)).pack(side='left')

        # Progress header
        ph = tk.Frame(bot, bg=p['secondary_panel_bg']); self.tm.register(ph, bg='secondary_panel_bg'); ph.pack(fill='x')
        self.prog_title = tk.Label(ph, text='TIẾN TRÌNH RENDER  •  Sẵn sàng', bg=p['secondary_panel_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -10))
        self.tm.register(self.prog_title, bg='secondary_panel_bg', fg='text_primary')
        self.prog_title.pack(side='left')
        self.prog_pct = tk.Label(ph, text='0%', bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -11))
        self.tm.register(self.prog_pct, bg='secondary_panel_bg', fg='accent')
        self.prog_pct.pack(side='right')

        self.prog_bar = ttk.Progressbar(bot, mode='determinate', maximum=100)
        self.prog_bar.pack(fill='x', pady=(4, 4))

        self.prog_detail = tk.Label(bot, text='Chọn cấu hình và nhấn Xuất Video hoặc Kiểm tra trước khi xuất.',
                                    bg=p['secondary_panel_bg'], fg=p['text_muted'], anchor='w', font=('Consolas', -10))
        self.tm.register(self.prog_detail, bg='secondary_panel_bg', fg='text_muted')
        self.prog_detail.pack(fill='x', pady=(0, 8))

        self.btn_row = tk.Frame(bot, bg=p['secondary_panel_bg'])
        self.tm.register(self.btn_row, bg='secondary_panel_bg')
        self.btn_row.pack(fill='x')
        self._render_buttons('idle')

    def _render_buttons(self, state):
        for w in self.btn_row.winfo_children():
            w.destroy()
        p = self.tm.colors

        def mbtn(txt, cmd, accent=False, side='left'):
            b = tk.Button(
                self.btn_row, text=txt, command=cmd, bd=0, relief='flat', padx=12, pady=6, cursor='hand2',
                bg=p['accent'] if accent else p['card_bg'],
                fg=p['active_button_text'] if accent else p['text_primary'],
                activebackground=p['accent_hover'] if accent else p['hover_bg'],
                activeforeground=p['active_button_text'] if accent else p['text_primary'],
                font=('Segoe UI Semibold' if accent else 'Segoe UI', -11),
            )
            b.pack(side=side, padx=3)
            return b

        if state == 'idle':
            mbtn('Kiểm tra trước khi xuất', self._do_dry_run)
            mbtn('Xuất thử 5s', lambda: self._start_export(test_seconds=5))
            mbtn('Xuất Video', lambda: self._start_export(test_seconds=0), accent=True, side='right')
            mbtn('Đóng', self._on_close, side='right')
        elif state == 'running':
            mbtn('Thu nhỏ', self.iconify)
            mbtn('Hủy xuất', self._cancel_export, accent=True, side='right')
        elif state == 'done':
            mbtn('Sao chép báo cáo', self._copy_report)
            mbtn('Mở thư mục', self._open_output_dir)
            mbtn('Xem video', self._play_output)
            mbtn('Xuất lại', lambda: self._render_buttons('idle'), accent=True, side='right')
            mbtn('Đóng', self._on_close, side='right')
        elif state == 'error':
            mbtn('Sao chép lỗi', self._copy_error)
            mbtn('Đổi sang CPU', lambda: (self.v_engine.set('CPU Software'), self._start_export(0)))
            mbtn('Thử lại', lambda: self._start_export(0), accent=True, side='right')
            mbtn('Đóng', self._on_close, side='right')

    # ---------- CONFIG & PLAN ----------
    def _build_config(self):
        try:
            w = int(self.v_w.get()) if self.v_res_preset.get() != 'Giữ nguyên theo Timeline' else 0
            h = int(self.v_h.get()) if self.v_res_preset.get() != 'Giữ nguyên theo Timeline' else 0
        except ValueError:
            w, h = 0, 0
        try:
            tmb = max(0.0, float(self.v_target_mb.get() or 0))
        except ValueError:
            tmb = 0.0
        return EE.ExportConfig(
            filename=self.v_name.get().strip(),
            output_dir=self.v_dir.get().strip(),
            container=self.v_container.get(),
            vcodec=self.v_vcodec.get(),
            engine_choice=self.v_engine.get(),
            width=w, height=h, fit_mode=self.v_fit.get(),
            fps_label=self.v_fps.get(), fps_mode=self.v_fps_mode.get(),
            quality=self.v_quality.get(), rate_mode=self.v_rate_mode.get(),
            crf=int(self.v_crf.get()), target_size_mb=tmb,
            color_mode=self.v_color.get(), bit_depth=self.v_bitdepth.get(),
            faststart=bool(self.v_faststart.get()),
            audio_mode=self.v_audio_mode.get(), acodec=self.v_acodec.get(),
            abitrate=self.v_abitrate.get(), arate=self.v_arate.get(), achannels=self.v_achannels.get(),
            normalize_audio=bool(self.v_norm.get()), limit_audio=bool(self.v_limit.get()),
            duck_bgm=bool(self.v_duck.get()), remove_orig_audio=bool(self.v_rm_orig.get()),
            sub_s1=bool(self.v_sub_s1.get()), sub_s2=bool(self.v_sub_s2.get()),
            sub_t1=bool(self.v_sub_t1.get()), sub_method=self.v_sub_method.get(),
            range_mode=self.v_range_mode.get(), in_ms=int(self.v_in_ms.get()), out_ms=int(self.v_out_ms.get()),
            priority=self.v_priority.get(),
            layers={k: bool(v.get()) for k, v in self.layer_vars.items()},
        )

    def _refresh_plan(self):
        if not self.winfo_exists():
            return
        cfg = self._build_config()
        plan = EE.plan_render(self.ui.m, cfg, self.probe)
        self.enc_pill.config(text=f'Tier {plan.tier}  •  {plan.encoder}')
        try:
            free_gb = shutil.disk_usage(cfg.output_dir).free / (1024 ** 3)
        except Exception:
            free_gb = 0.0
        if hasattr(self, 'est_lbl'):
            self.est_lbl.config(text=(
                f"Thời lượng: {ML.fmt_dur(plan.dur_ms)}   •   {plan.target_w}×{plan.target_h} @ {plan.target_fps:.2f}fps\n"
                f"Codec: {cfg.vcodec} ({plan.encoder})   •   Audio: {cfg.acodec} {cfg.abitrate}k\n"
                f"Dung lượng dự kiến: ~{plan.est_min_mb:.1f} – {plan.est_max_mb:.1f} MB\n"
                f"Ổ đĩa trống: {free_gb:.1f} GB   •   Tạm cần: ~{plan.temp_need_mb:.0f} MB"
            ))
        if hasattr(self, 'plan_lbl'):
            self.plan_lbl.config(text=(
                f"Engine: {plan.tier_name}\n"
                f"Encoder: {plan.encoder}\n"
                f"Lý do: {plan.reason}\n"
                f"Trạng thái: Sẵn sàng"
            ))

    # ---------- ACTIONS ----------
    def _pick_dir(self):
        d = fd.askdirectory(parent=self, initialdir=self.v_dir.get())
        if d:
            self.v_dir.set(d)
            self._refresh_plan()

    def _on_res_preset(self, _e=None):
        sel = self.v_res_preset.get()
        for nm, w, h in EE.RESOLUTION_PRESETS:
            if nm == sel:
                if w and h:
                    self.v_w.set(str(w)); self.v_h.set(str(h))
                else:
                    self.v_w.set(str(self.ui.m.get('w') or 1920))
                    self.v_h.set(str(self.ui.m.get('h') or 1080))
                break
        self._refresh_plan()

    def _apply_auto(self):
        self.v_engine.set('AUTO')
        self.v_container.set('MP4')
        self.v_vcodec.set('H.264 / AVC')
        self.v_quality.set('Khuyến nghị')
        self.v_fps.set('Auto theo Timeline')
        self._refresh_plan()

    def _apply_quick_preset(self, name):
        pr = EE.QUICK_PRESETS.get(name)
        if not pr:
            return
        self.v_container.set(pr['container'])
        self.v_vcodec.set(pr['vcodec'])
        self.v_quality.set(pr['quality'])
        self.v_acodec.set(pr['acodec'])
        self.v_abitrate.set(pr['abitrate'])
        self.v_arate.set(pr['arate'])
        if pr['w'] and pr['h']:
            self.v_res_preset.set('Tùy chỉnh')
            self.v_w.set(str(pr['w'])); self.v_h.set(str(pr['h']))
        else:
            self.v_res_preset.set('Giữ nguyên theo Timeline')
        self._refresh_plan()

    def _do_dry_run(self):
        cfg = self._build_config()
        items = EE.dry_run_validate(self.ui.m, cfg, self.probe)
        lines = []
        for lvl, msg in items:
            tag = '✓' if lvl == 'ok' else ('⚠' if lvl == 'warn' else '✖')
            lines.append(f'{tag}  {msg}')
        mb.showinfo('Kiểm tra trước khi xuất (Dry Run)', '\n'.join(lines), parent=self)

    def _start_export(self, test_seconds=0):
        if self.running:
            return
        cfg = self._build_config()
        checks = EE.dry_run_validate(self.ui.m, cfg, self.probe)
        errs = [msg for lvl, msg in checks if lvl == 'err']
        if errs:
            mb.showerror('Không thể xuất video', '\n'.join(errs), parent=self)
            return
        dest = Path(cfg.output_dir) / f'{cfg.filename}.{cfg.container.lower()}'
        if test_seconds == 0 and dest.exists():
            if not mb.askyesno('Ghi đè tệp?', f'Tệp {dest.name} đã tồn tại. Bạn có muốn ghi đè không?', parent=self):
                return
            cfg.overwrite = True

        self.running = True
        self._render_buttons('running')
        self.prog_bar.configure(value=0)
        self.prog_pct.config(text='0%')

        def on_prog(pct, stage, extra):
            def ui_upd():
                if not self.winfo_exists():
                    return
                self.prog_bar.configure(value=pct)
                self.prog_pct.config(text=f'{pct:.0f}%')
                self.prog_title.config(text=f'TIẾN TRÌNH RENDER  •  {stage}')
                fps_s = extra.get('fps', '—')
                spd_s = extra.get('speed', '—')
                el = extra.get('elapsed_s', 0.0)
                sz = extra.get('size_bytes', 0) / (1024 * 1024)
                eng = extra.get('engine', '')
                self.prog_detail.config(text=f'{eng}  |  FPS: {fps_s}  |  Tốc độ: {spd_s}  |  Đã ghi: {sz:.1f} MB  |  {el:.1f}s')
            self.ui.q.put(ui_upd)

        def on_done(rep):
            def ui_done():
                self.running = False
                self.last_report = rep
                if not self.winfo_exists():
                    return
                self.prog_bar.configure(value=100)
                self.prog_pct.config(text='100%')
                self.prog_title.config(text='TIẾN TRÌNH RENDER  •  Hoàn tất & Đã kiểm định!')
                self.prog_detail.config(text=(
                    f"{rep['filename']}  •  {rep['w']}×{rep['h']} @ {rep['fps']:.1f}fps  •  "
                    f"{rep['size_mb']:.2f} MB  •  {rep['total_s']:.1f}s ({rep['realtime_speed']:.1f}x)  •  {rep['tier']} ({rep['encoder']})"
                ))
                self._render_buttons('done')
                self.ui.status(f"Đã xuất thành công: {rep['filename']} ({rep['size_mb']:.1f} MB)")
            self.ui.q.put(ui_done)

        def on_err(msg, _detail):
            def ui_err():
                self.running = False
                self.last_error = msg
                if not self.winfo_exists():
                    return
                self.prog_title.config(text='TIẾN TRÌNH RENDER  •  Lỗi / Đã hủy')
                self.prog_detail.config(text=msg[:130])
                self._render_buttons('error')
            self.ui.q.put(ui_err)

        self.runner = EE.ExportJobRunner(
            self.ui.m, cfg, self.probe,
            on_progress=on_prog, on_done=on_done, on_error=on_err, test_seconds=test_seconds,
        )
        threading.Thread(target=self.runner.run_sync, daemon=True).start()

    def _cancel_export(self):
        if self.runner:
            self.runner.cancel()

    def _copy_report(self):
        if not self.last_report:
            return
        r = self.last_report
        txt = (
            f"TỔNG KẾT XUẤT VIDEO — DM TOOL\n"
            f"Tên tệp: {r['filename']}\nThư mục: {r['folder']}\n"
            f"Độ phân giải: {r['w']}×{r['h']} @ {r['fps']:.2f}fps\n"
            f"Codec: {r['vcodec']} ({r['tier']} · {r['encoder']})\n"
            f"Dung lượng: {r['size_mb']:.2f} MB | Bitrate: {r['bitrate_kbps']} kbps\n"
            f"Tổng thời gian: {r['total_s']:.2f}s (Render: {r['render_s']:.2f}s | Tốc độ: {r['realtime_speed']:.2f}x)\n"
            f"Kiểm định FFprobe: Đạt"
        )
        self.clipboard_clear(); self.clipboard_append(txt)
        self.ui.status('Đã sao chép báo cáo xuất video')

    def _copy_error(self):
        self.clipboard_clear(); self.clipboard_append(self.last_error)

    def _open_output_dir(self):
        if self.last_report and os.name == 'nt':
            subprocess.Popen(['explorer', '/select,', self.last_report['dest']])

    def _play_output(self):
        if self.last_report and Path(self.last_report['dest']).is_file():
            self.ui.media_mgr.add_paths([self.last_report['dest']], on_update=lambda _: self.ui.tiles())
            os.startfile(self.last_report['dest']) if os.name == 'nt' else None

    # ---------- BATCH & CAPCUT ----------
    def _batch_add_current(self):
        if not self.ui.m.get('file'):
            return
        self.batch_items.append([self.v_name.get() + '.' + self.v_container.get().lower(), deepcopy(self.ui.m), self._build_config(), 'Chờ'])
        self._batch_refresh()

    def _batch_add_files(self):
        files = fd.askopenfilenames(parent=self, filetypes=[('Video', '*.mp4 *.mov *.mkv *.webm *.avi')])
        for fp in files:
            m = C.new(fp)
            c = self._build_config()
            c.filename = Path(fp).stem + '_DM'
            self.batch_items.append([c.filename + '.' + c.container.lower(), m, c, 'Chờ'])
        self._batch_refresh()

    def _batch_remove(self):
        sel = self.batch_lb.curselection()
        if sel:
            self.batch_items.pop(sel[0])
            self._batch_refresh()

    def _batch_refresh(self):
        self.batch_lb.delete(0, 'end')
        for idx, (nm, _m, _c, st) in enumerate(self.batch_items, 1):
            self.batch_lb.insert('end', f'{idx:02d}. [{st}]  {nm}')

    def _batch_run(self):
        if self.running or not self.batch_items:
            return
        self.running = True
        self._render_buttons('running')

        def work():
            for idx, item in enumerate(self.batch_items):
                if item[3] == 'Hoàn tất':
                    continue
                item[3] = 'Đang xuất'
                self.ui.q.put(self._batch_refresh)
                r = EE.ExportJobRunner(item[1], item[2], self.probe)
                rep = r.run_sync()
                item[3] = 'Hoàn tất' if rep else 'Lỗi'
                self.ui.q.put(self._batch_refresh)
            def fin():
                self.running = False
                self._render_buttons('idle')
                self.ui.status('Hoàn tất hàng đợi xuất video')
            self.ui.q.put(fin)

        threading.Thread(target=work, daemon=True).start()

    def _do_capcut_export(self):
        dest = fd.askdirectory(parent=self, title='Chọn thư mục lưu gói tài nguyên CapCut')
        if not dest:
            return
        files = EE.export_capcut_package(self.ui.m, dest, self.v_cc_vid.get(), self.v_cc_aud.get(), self.v_cc_sub.get())
        mb.showinfo('Xuất gói CapCut thành công', f'Đã xuất {len(files)} tệp tài nguyên vào:\n{dest}', parent=self)

    def _on_close(self):
        if self.running:
            self.iconify()
            return
        self.destroy()
