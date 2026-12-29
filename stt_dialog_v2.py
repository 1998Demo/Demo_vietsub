"""DM Tun VN • Smart STT Studio (2-Column Theme-Synced, Non-Blocking, 8-Stage Progress & Verification).
- Header: TV | Bóc phụ đề thông minh (STT) + live status pill + X
- Left Column (40%, scrollable):
    Nhóm 01 — Nguồn & Phạm vi
    Nhóm 02 — Model nhận diện (+ nút tải model trực tiếp)
    Nhóm 03 — Nhận diện thông minh (11 tùy chọn + Phân biệt người nói + mục Nâng cao thu gọn)
    Nhóm 04 — Tùy chọn hoàn thành
- Right Column (60%):
    Waveform + Mini Transport + Live 8-stage metrics
    4-Column Editable Phụ đề gốc (Thời gian | Nhân vật | Nội dung | Trạng thái)
    Quick Edit + Manual Speaker Assign + Re-run selected cue / Re-run all suspicious regions
    Post-STT Detailed Summary Card + Collapsible Log
- Fixed Footer: [Tự động đóng khi hoàn thành] [Lưu cấu hình] | Idle / Running (Thu nhỏ / Tạm dừng / Dừng) / Done ([Đóng] [Bóc lại] [Dịch toàn bộ N dòng])."""
from pathlib import Path
import threading
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk

import ai_runtime_core as AIR
import smart_stt_engine as SSE
import studio_core as C
import subtitle_recovery_engine as SRE
from studio_core import E


def _fmt_tc(ms):
    ms = max(0, int(ms or 0))
    h = ms // 3600000
    m = (ms // 60000) % 60
    s = (ms // 1000) % 60
    rem = ms % 1000
    if h > 0:
        return f'{h:02d}:{m:02d}:{s:02d}.{rem:03d}'
    return f'{m:02d}:{s:02d}.{rem:03d}'


def _fmt_dur_short(ms):
    ms = max(0, int(ms or 0))
    s = ms // 1000
    m, sec = divmod(s, 60)
    h, m = divmod(m, 60)
    return f'{h:02d}:{m:02d}:{sec:02d}' if h > 0 else f'{m:02d}:{sec:02d}'


class ManualSTTDialog(tk.Toplevel):
    """2-Column Theme-Synced Smart STT Studio matching DM Tun VN design & §14–§16."""

    def __init__(self, ui, target_clip=None):
        import stt_studio as SS
        self._SS = SS
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['app_bg'])
        self.title('TV | Bóc phụ đề thông minh (Smart STT)')
        self.transient(ui.r)
        if hasattr(ui, 'brand'):
            ui.brand.apply_window_icon(self)
        self._theme_manager = self.tm
        self.tm.register(self, bg='app_bg')
        self.tm.track_window(self)

        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(1140, max(920, sw - 40)), min(740, max(600, sh - 60))
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(900, 600)

        self.target_clip = target_clip
        self.prefs = SS.load_stt_prefs()
        self.external_file = ''
        self.runner = None
        self.state = 'idle'
        self.job_state = AIR.JobState.READY
        self.last_report = None
        self.last_error = ''
        self._models_list = []
        self._log_open = False
        self._adv_open = False
        self._sel_cue_id = None
        self._probe_gen = 0
        self._model_gen = 0
        self._wave_timer = None
        self._tv_insert_after = None
        self._last_sub_sig = None
        self._retranscribing = False
        self._rec_gen = 0
        self._rec_cancel_ev = threading.Event()
        self._filter_mode = 'all'  # all | review | missing | recovered
        self._mode_btns = {}
        self._filter_btns = {}

        self._init_vars()
        self._build_ui()
        self._set_state('idle')
        # Non-blocking lazy init: window renders immediately (<15ms), probes/models run off UI thread
        self._refresh_source_info(async_probe=True)
        self._refresh_models(async_scan=True)
        self._refresh_sub_list()
        self._schedule_waveform_draw(10)

        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme_changed, owner=self)
        self.protocol('WM_DELETE_WINDOW', self._on_close_btn)
        self.bind('<Escape>', lambda _e: self._on_close_btn())

    def on_reopen(self, target_clip=None):
        """Lightweight Panel Reuse hook (<15ms): restores cached dialog without rebuilding widgets or duplicating jobs."""
        if target_clip is not None:
            self.target_clip = target_clip
        if not (self.runner and self.runner.running):
            self._refresh_source_info(async_probe=True)
            self._refresh_sub_list()
            self._schedule_waveform_draw(25)
        else:
            self._sync_pause_btn_label()

    def _init_vars(self):
        SS = self._SS
        pr = self.prefs
        default_scope = 'Clip đang chọn' if self.target_clip is not None else 'Toàn bộ video'
        self.v_source_kind = tk.StringVar(value='Clip đang chọn trên Timeline' if self.target_clip else 'Video đang mở (V1)')
        self.v_source_mode = tk.StringVar(value=pr.get('source_mode', SS.SOURCE_MODES[0]))
        self.v_scope = tk.StringVar(value=default_scope)
        self.v_custom_from = tk.StringVar(value='00:00')
        self.v_custom_to = tk.StringVar(value=E.stamp(self.ui.m.get('dur', 0))[3:8])
        self.v_lang = tk.StringVar(value=pr.get('language', SS.LANGUAGES[0][0]))
        self.v_engine = tk.StringVar(value=pr.get('engine', SS.ENGINES[0]))
        self.v_model = tk.StringVar(value=pr.get('model', ''))
        self.v_device = tk.StringVar(value=pr.get('device') or 'Auto (GPU/CPU)')
        sp_def = pr.get('speed_mode', 'Cân bằng')
        if sp_def == 'Chính xác':
            sp_def = 'Chính xác cao'
        self.v_speed_mode = tk.StringVar(value=sp_def)
        self.v_track = tk.StringVar(value=pr.get('target_track', 'S1'))
        self.v_conflict = tk.StringVar(value=pr.get('conflict_mode', SS.CONFLICT_MODES[0]))

        # Nhóm 03 — Nhận diện thông minh (5 core checkboxes + advanced)
        self.v_short_dialogue = tk.BooleanVar(value=bool(pr.get('short_dialogue', True)))
        self.v_word_ts = tk.BooleanVar(value=bool(pr.get('word_timestamps', True)))
        self.v_smart_seg = tk.BooleanVar(value=bool(pr.get('smart_segmentation', True)))
        self.v_missing_rec = tk.BooleanVar(value=bool(pr.get('missing_speech_recovery', True)))
        self.v_protect_interj = tk.BooleanVar(value=bool(pr.get('protect_interjections', True)))
        self.v_clean = tk.BooleanVar(value=bool(pr.get('clean_stt', True)))
        self.v_dedup = tk.BooleanVar(value=bool(pr.get('deduplicate', True)))
        self.v_check_ts = tk.BooleanVar(value=bool(pr.get('check_timestamps', True)))
        self.v_protect_manual = tk.BooleanVar(value=bool(pr.get('protect_manual', True)))
        self.v_speaker_diar = tk.BooleanVar(value=bool(pr.get('speaker_diarization', False)))
        self.v_speaker_mode = tk.StringVar(value=pr.get('speaker_mode', SSE.SPEAKER_MODES[0]))
        self.v_audio_opt = tk.BooleanVar(value=bool(pr.get('audio_optimize', True)))
        self.v_ocr_check = tk.BooleanVar(value=bool(pr.get('ocr_crosscheck', True)))
        self.v_fusion_mode = tk.StringVar(value=pr.get('fusion_mode', SS.FUSION_MODES[0]))

        # Nâng cao (collapsible)
        self.v_pass3 = tk.BooleanVar(value=bool(pr.get('pass3_high_acc', False)))
        self.v_vad_thresh = tk.StringVar(value=str(pr.get('vad_threshold', 0.35)))
        self.v_min_speech = tk.StringVar(value=str(pr.get('min_speech_ms', 80)))
        self.v_min_sil = tk.StringVar(value=str(pr.get('min_silence_ms', 180)))
        self.v_speech_pad = tk.StringVar(value=str(pr.get('speech_pad_ms', 200)))
        self.v_max_chars_vi = tk.StringVar(value=str(pr.get('max_chars_vi', 38)))
        self.v_max_chars_cjk = tk.StringVar(value=str(pr.get('max_chars_cjk', 14)))
        self.v_target_cps = tk.StringVar(value=str(pr.get('target_cps_vi', 18)))

        # Nhóm 04 — Hoàn thành
        self.v_auto_tl = tk.BooleanVar(value=bool(pr.get('auto_update_timeline', True)))
        self.v_notify = tk.BooleanVar(value=bool(pr.get('notify_result', True)))
        self.v_save_def = tk.BooleanVar(value=bool(pr.get('save_default', False)))
        self.v_auto_close = tk.BooleanVar(value=bool(pr.get('auto_close', False)))

        self.v_edit_cue = tk.StringVar(value='')
        self.v_edit_spk = tk.StringVar(value='SPEAKER_01')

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
        tk.Label(hdr, text='  |  Smart STT — Bóc phụ đề chính xác cao', bg=p['title_bar_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -15)).pack(side='left')
        tk.Button(hdr, text='✕', command=self._on_close_btn, bg=p['title_bar_bg'], fg=p['text_secondary'],
                  activebackground=p['hover_bg'], activeforeground=p['text_primary'],
                  bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -13)).pack(side='right')
        self.state_badge = tk.Label(hdr, text='● Sẵn sàng', bg=p['accent_bg'], fg=p['status_ok'],
                                    font=('Segoe UI Semibold', -11), padx=10, pady=3)
        self.state_badge.pack(side='right', padx=(0, 8))

        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # ---------- FIXED FOOTER ----------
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
        ).pack(side='left', padx=(0, 12))
        tk.Checkbutton(
            chk_wrap, text='Lưu cấu hình mặc định', variable=self.v_save_def,
            bg=p['title_bar_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
            activebackground=p['title_bar_bg'], font=('Segoe UI', -10),
        ).pack(side='left')
        self.btn_bar = tk.Frame(self.footer, bg=p['title_bar_bg'])
        self.btn_bar.grid(row=0, column=1, sticky='e')

        # ---------- 2-COLUMN BODY (40% LEFT / 60% RIGHT) ----------
        body = tk.Frame(self, bg=p['app_bg'], padx=14, pady=10)
        body.pack(fill='both', expand=True)
        self._body = body
        body.columnconfigure(0, weight=40, uniform='stt_cols')
        body.columnconfigure(1, weight=60, uniform='stt_cols')
        body.rowconfigure(0, weight=1)

        # ===== LEFT COLUMN (SCROLLABLE): 4 NHÓM CẤU HÌNH =====
        left_wrap = tk.Frame(body, bg=p['main_panel_bg'],
                             highlightthickness=1, highlightbackground=p['border_secondary'])
        left_wrap.grid(row=0, column=0, sticky='nsew', padx=(0, 12))
        self._left = left_wrap

        l_cv = tk.Canvas(left_wrap, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        l_sb = ttk.Scrollbar(left_wrap, orient='vertical', command=l_cv.yview)
        left = tk.Frame(l_cv, bg=p['main_panel_bg'], padx=12, pady=10)
        self._left_cv = l_cv
        self._left_inner = left

        l_win = l_cv.create_window((0, 0), window=left, anchor='nw')
        l_cv.configure(yscrollcommand=l_sb.set)
        l_sb.pack(side='right', fill='y')
        l_cv.pack(side='left', fill='both', expand=True)
        left.bind('<Configure>', lambda _e: l_cv.configure(scrollregion=l_cv.bbox('all')))
        l_cv.bind('<Configure>', lambda e: l_cv.itemconfigure(l_win, width=e.width))
        l_cv.bind('<Enter>', lambda _e: l_cv.bind_all('<MouseWheel>', self._on_left_wheel))
        l_cv.bind('<Leave>', lambda _e: l_cv.unbind_all('<MouseWheel>'))

        def _sec_title(txt):
            tk.Label(left, text=txt, bg=p['main_panel_bg'], fg=p['accent'],
                     font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x', pady=(8, 4))

        # --- NHÓM 01: NGUỒN & PHẠM VI ---
        tk.Label(left, text='01 • NGUỒN & PHẠM VI', bg=p['main_panel_bg'], fg=p['accent'],
                 font=('Segoe UI Semibold', -11), anchor='w').pack(fill='x', pady=(0, 4))
        r_src = tk.Frame(left, bg=p['main_panel_bg']); r_src.pack(fill='x', pady=(0, 2))
        cb_sk = ttk.Combobox(r_src, textvariable=self.v_source_kind, state='readonly',
                             values=['Video đang mở (V1)', 'Clip đang chọn trên Timeline', 'Tệp ngoài...'])
        cb_sk.pack(side='left', fill='x', expand=True, padx=(0, 4))
        cb_sk.bind('<<ComboboxSelected>>', lambda _e: self._on_source_kind_change())
        tk.Button(r_src, text='📁', command=self._pick_external_file, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=8, pady=3, cursor='hand2').pack(side='left')
        self.meta_lbl = tk.Label(left, text='', bg=p['main_panel_bg'], fg=p['text_muted'],
                                 font=('Segoe UI', -9), anchor='w')
        self.meta_lbl.pack(fill='x', pady=(0, 4))

        sc_card = tk.Frame(left, bg=p['accent_bg'], padx=8, pady=5,
                           highlightthickness=1, highlightbackground=p['accent'])
        sc_card.pack(fill='x', pady=(0, 3))
        self._sc_card = sc_card
        tk.Label(sc_card, text='Phạm vi:', bg=p['accent_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -10)).pack(side='left')
        cb_sc = ttk.Combobox(sc_card, textvariable=self.v_scope, state='readonly', width=16,
                             values=['Toàn bộ video', 'Clip đang chọn', 'Vùng In/Out'])
        cb_sc.pack(side='right')
        cb_sc.bind('<<ComboboxSelected>>', lambda _e: self._refresh_source_info())
        self.range_lbl = tk.Label(left, text='', bg=p['main_panel_bg'], fg=p['accent'],
                                  font=('Consolas', -10), anchor='w')
        self.range_lbl.pack(fill='x', pady=(0, 4))

        r_sm = tk.Frame(left, bg=p['main_panel_bg']); r_sm.pack(fill='x', pady=(0, 4))
        tk.Label(r_sm, text='Nguồn phụ đề:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        ttk.Combobox(r_sm, textvariable=self.v_source_mode, state='readonly', width=24,
                     values=list(SS.SOURCE_MODES)).pack(side='right', fill='x', expand=True, padx=(6, 0))

        r_lt = tk.Frame(left, bg=p['main_panel_bg']); r_lt.pack(fill='x', pady=(0, 4))
        c_l = tk.Frame(r_lt, bg=p['main_panel_bg']); c_l.pack(side='left', fill='x', expand=True, padx=(0, 4))
        tk.Label(c_l, text='Ngôn ngữ', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w').pack(fill='x')
        ttk.Combobox(c_l, textvariable=self.v_lang, state='readonly', values=[x[0] for x in SS.LANGUAGES]).pack(fill='x', pady=(2, 0))
        c_t = tk.Frame(r_lt, bg=p['main_panel_bg']); c_t.pack(side='left', fill='x', expand=True, padx=(4, 0))
        tk.Label(c_t, text='Track đích', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w').pack(fill='x')
        cb_tk = ttk.Combobox(c_t, textvariable=self.v_track, state='readonly', values=['S1', 'S2'])
        cb_tk.pack(fill='x', pady=(2, 0))
        cb_tk.bind('<<ComboboxSelected>>', lambda _e: self._refresh_sub_list())

        ttk.Combobox(left, textvariable=self.v_conflict, state='readonly', values=list(SS.CONFLICT_MODES)).pack(fill='x', pady=(0, 4))

        # --- NHÓM 02: MODEL AI (3 CHẾ ĐỘ + MODEL CHÍNH + LOCAL OFFLINE) ---
        _sec_title('02 • MODEL AI')
        r_modes = tk.Frame(left, bg=p['main_panel_bg']); r_modes.pack(fill='x', pady=(0, 5))
        for m_lbl in SS.SPEED_MODES:
            b = tk.Button(
                r_modes, text=m_lbl, command=lambda v=m_lbl: self._select_speed_mode(v),
                bg=p['card_bg'], fg=p['text_primary'], bd=0, highlightthickness=1,
                highlightbackground=p['border_primary'], padx=6, pady=4, cursor='hand2',
                font=('Segoe UI Semibold', -10),
            )
            b.pack(side='left', fill='x', expand=True, padx=(0, 4))
            self._mode_btns[m_lbl] = b
        self._refresh_mode_pills()

        cb_eng = ttk.Combobox(left, textvariable=self.v_engine, state='readonly', values=list(SS.ENGINES))
        cb_eng.pack(fill='x', pady=(0, 4))
        cb_eng.bind('<<ComboboxSelected>>', lambda _e: self._refresh_models())

        r_mod = tk.Frame(left, bg=p['main_panel_bg']); r_mod.pack(fill='x', pady=(0, 4))
        self.cb_mod = ttk.Combobox(r_mod, textvariable=self.v_model, state='readonly')
        self.cb_mod.pack(side='left', fill='x', expand=True, padx=(0, 4))
        self.cb_mod.bind('<<ComboboxSelected>>', lambda _e: self._update_model_ready_badge())
        tk.Button(r_mod, text='⬇ Tải model', command=self._open_model_manager, bg=p['card_bg'], fg=p['accent'],
                  bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                  padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='left')

        r_ds = tk.Frame(left, bg=p['main_panel_bg']); r_ds.pack(fill='x', pady=(0, 4))
        tk.Label(r_ds, text='Thiết bị:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        ttk.Combobox(r_ds, textvariable=self.v_device, state='readonly', values=['Auto (GPU/CPU)', 'CUDA (GPU)', 'CPU']).pack(side='right', fill='x', expand=True, padx=(8, 0))

        self.model_ready_lbl = tk.Label(
            left, text='● Kiểm tra model…     ● Local Offline',
            bg=p['main_panel_bg'], fg=p['status_ok'], font=('Segoe UI Semibold', -9), anchor='w',
        )
        self.model_ready_lbl.pack(fill='x', pady=(0, 2))
        diar_st = SSE.OfflineSpeakerDiarizer.status()
        vad_ok = SSE.SileroVADOnnx.is_available()
        self.model_aux_lbl = tk.Label(
            left,
            text=f"Silero VAD: {'Sẵn sàng' if vad_ok else 'Dự phòng'} • Diarization: {diar_st['backend']}",
            bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -9), anchor='w',
        )
        self.model_aux_lbl.pack(fill='x', pady=(0, 2))

        # --- NHÓM 03: NHẬN DIỆN THÔNG MINH (5 TÙY CHỌN CỐT LÕI §13) ---
        _sec_title('03 • NHẬN DIỆN THÔNG MINH')
        smart_checks = [
            ('Phục hồi câu thoại bị thiếu', self.v_missing_rec),
            ('Bảo vệ câu thoại ngắn', self.v_short_dialogue),
            ('Căn thời gian theo giọng nói', self.v_word_ts),
            ('Đối chiếu phụ đề trên video', self.v_ocr_check),
            ('Bảo vệ câu đã sửa thủ công', self.v_protect_manual),
        ]
        for lbl, var in smart_checks:
            tk.Checkbutton(
                left, text=lbl, variable=var,
                bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                activebackground=p['main_panel_bg'], font=('Segoe UI', -10), anchor='w',
            ).pack(fill='x', pady=0)

        # Collapsible Thiết lập nâng cao (VAD, CPS, Diarization, Audio Opt, Pass 3)
        self.btn_adv = tk.Button(left, text='▸  Thiết lập nâng cao (VAD / CPS / Nhân vật / Pass 3)', command=self._toggle_adv, anchor='w',
                                 bg=p['card_bg'], fg=p['text_secondary'], bd=0, padx=8, pady=4,
                                 cursor='hand2', font=('Segoe UI Semibold', -10))
        self.btn_adv.pack(fill='x', pady=(6, 2))
        self.adv_frame = tk.Frame(left, bg=p['secondary_panel_bg'], padx=8, pady=6)

        adv_checks = [
            ('Tự động nhận diện nhân vật (chỉ bật khi cần lồng tiếng nhiều giọng)', self.v_speaker_diar),
            ('Tối ưu âm thanh / tách giọng khi nhạc nền lớn', self.v_audio_opt),
            ('Dùng Whisper Large-v3 quét đối chiếu vùng lỗi (Pass 3)', self.v_pass3),
            ('Tự động chia câu thông minh & bảo vệ từ cảm thán', self.v_smart_seg),
            ('Làm sạch an toàn & chống trùng vùng chồng lấn', self.v_clean),
        ]
        for lbl, var in adv_checks:
            tk.Checkbutton(self.adv_frame, text=lbl, variable=var,
                           bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                           activebackground=p['secondary_panel_bg'], font=('Segoe UI', -9), anchor='w').pack(fill='x', pady=0)

        r_spk = tk.Frame(self.adv_frame, bg=p['secondary_panel_bg']); r_spk.pack(fill='x', pady=(3, 3))
        tk.Label(r_spk, text='Chế độ người nói:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -9)).pack(side='left')
        ttk.Combobox(r_spk, textvariable=self.v_speaker_mode, state='readonly', width=18,
                     values=list(SSE.SPEAKER_MODES)).pack(side='right')

        r_fus = tk.Frame(self.adv_frame, bg=p['secondary_panel_bg']); r_fus.pack(fill='x', pady=(1, 3))
        tk.Label(r_fus, text='Chế độ ASR/OCR:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -9)).pack(side='left')
        ttk.Combobox(r_fus, textvariable=self.v_fusion_mode, state='readonly', width=22,
                     values=list(SS.FUSION_MODES)).pack(side='right')

        def _adv_row(label, var):
            rf = tk.Frame(self.adv_frame, bg=p['secondary_panel_bg']); rf.pack(fill='x', pady=1)
            tk.Label(rf, text=label, bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -9)).pack(side='left')
            tk.Entry(rf, textvariable=var, width=8, bg=p['input_bg'], fg=p['text_primary'],
                     insertbackground=p['text_primary'], bd=0, font=('Consolas', -10)).pack(side='right')

        _adv_row('VAD threshold (0.20–0.65):', self.v_vad_thresh)
        _adv_row('Min speech (ms):', self.v_min_speech)
        _adv_row('Min silence (ms):', self.v_min_sil)
        _adv_row('Speech pad (ms):', self.v_speech_pad)
        _adv_row('Ký tự/dòng Tiếng Việt:', self.v_max_chars_vi)
        _adv_row('Ký tự/dòng Tiếng Trung:', self.v_max_chars_cjk)
        _adv_row('CPS mục tiêu Tiếng Việt:', self.v_target_cps)

        # --- NHÓM 04: TÙY CHỌN HOÀN THÀNH ---
        _sec_title('04 • TÙY CHỌN HOÀN THÀNH')
        tk.Checkbutton(left, text='Tự động cập nhật Timeline', variable=self.v_auto_tl,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['main_panel_bg'], font=('Segoe UI', -10), anchor='w').pack(fill='x')
        tk.Checkbutton(left, text='Thông báo kết quả sau khi hoàn tất', variable=self.v_notify,
                       bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['main_panel_bg'], font=('Segoe UI', -10), anchor='w').pack(fill='x')

        # ===== RIGHT COLUMN: NGHE & KIỂM TRA + 8-STAGE PROGRESS + VERIFICATION =====
        right = tk.Frame(body, bg=p['secondary_panel_bg'], padx=14, pady=10,
                         highlightthickness=1, highlightbackground=p['border_secondary'])
        right.grid(row=0, column=1, sticky='nsew')
        self._right = right

        r_rh = tk.Frame(right, bg=p['secondary_panel_bg']); r_rh.pack(fill='x', pady=(0, 4))
        tk.Label(r_rh, text='🔊  Nghe, kiểm tra & khôi phục phụ đề', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(side='left')
        self.btn_scan_missing = tk.Button(r_rh, text='↻ Khôi phục tất cả', command=self._rerun_suspicious_regions, bg=p['card_bg'], fg=p['accent'],
                  bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                  padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.btn_scan_missing.pack(side='right', padx=(4, 0))
        tk.Button(r_rh, text='Khôi phục câu chọn', command=self._rerun_selected_cue, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                  padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right', padx=(4, 0))
        tk.Button(r_rh, text='↶ Hoàn tác', command=self._undo_stt_action, bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                  padx=7, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right', padx=(4, 0))
        tk.Button(r_rh, text='Kiểm tra toàn bộ', command=self._audit_all_subtitles, bg=p['card_bg'], fg=p['text_secondary'],
                  bd=0, highlightthickness=1, highlightbackground=p['border_primary'],
                  padx=7, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

        # Waveform Canvas
        self.wave_cv = tk.Canvas(right, height=52, bg=p['app_bg'], highlightthickness=1, highlightbackground=p['border_secondary'])
        self.wave_cv.pack(fill='x', pady=(0, 4))
        self.wave_cv.bind('<Configure>', lambda _e: self._schedule_waveform_draw(35))

        # Mini Transport
        r_tr = tk.Frame(right, bg=p['secondary_panel_bg']); r_tr.pack(fill='x', pady=(0, 6))
        self.btn_play = tk.Button(r_tr, text='▶', command=self._toggle_play, bg=p['accent'], fg=p['active_button_text'],
                                  bd=0, width=3, pady=2, cursor='hand2', font=('Segoe UI Bold', -11))
        self.btn_play.pack(side='left', padx=(0, 6))
        self.tc_lbl = tk.Label(r_tr, text=f'00:00.000 / {_fmt_tc(self.ui.m.get("dur", 0))}',
                               bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Consolas', -11))
        self.tc_lbl.pack(side='left')
        self.stats_lbl = tk.Label(r_tr, text='0.0s • 0 câu • Ngắn: 0 • NV: 0 • Kiểm tra: 0',
                                  bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10))
        self.stats_lbl.pack(side='right')

        # Phụ đề gốc header + 4 filter pills (§13)
        r_sh = tk.Frame(right, bg=p['secondary_panel_bg']); r_sh.pack(fill='x', pady=(0, 3))
        tk.Label(r_sh, text='Phụ đề gốc', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -11)).pack(side='left')
        self.cnt_badge = tk.Label(r_sh, text='0 dòng', bg=p['card_bg'], fg=p['accent'],
                                  font=('Segoe UI Semibold', -10), padx=8, pady=1)
        self.cnt_badge.pack(side='left', padx=(8, 0))
        flt_bar = tk.Frame(r_sh, bg=p['secondary_panel_bg'])
        flt_bar.pack(side='right')
        for fkey, flbl in (('all', 'Tất cả'), ('review', 'Câu lỗi'), ('missing', 'Câu thiếu'), ('recovered', 'Đã phục hồi')):
            fb = tk.Button(
                flt_bar, text=flbl, command=lambda k=fkey: self._set_filter_mode(k),
                bg=p['card_bg'], fg=p['text_secondary'], bd=0, highlightthickness=1,
                highlightbackground=p['border_secondary'], padx=6, pady=1, cursor='hand2',
                font=('Segoe UI Semibold', -9),
            )
            fb.pack(side='left', padx=(3, 0))
            self._filter_btns[fkey] = fb
        self._refresh_filter_pills()

        self._apply_tv_style()
        tv_f = tk.Frame(right, bg=p['secondary_panel_bg'])
        tv_f.pack(fill='both', expand=True, pady=(0, 4))
        self.tv = ttk.Treeview(tv_f, columns=('idx', 'tc', 'spk', 'txt', 'ocr', 'st'), show='headings', selectmode='browse', style='DMStt.Treeview', height=8)
        self.tv.heading('idx', text='STT')
        self.tv.heading('tc', text='Thời gian')
        self.tv.heading('spk', text='Người nói')
        self.tv.heading('txt', text='Lời thoại gốc')
        self.tv.heading('ocr', text='OCR đối chiếu')
        self.tv.heading('st', text='Trạng thái')
        self.tv.column('idx', width=34, minwidth=30, stretch=False, anchor='center')
        self.tv.column('tc', width=118, minwidth=100, stretch=False, anchor='center')
        self.tv.column('spk', width=72, minwidth=60, stretch=False, anchor='center')
        self.tv.column('txt', width=205, minwidth=130, stretch=True)
        self.tv.column('ocr', width=140, minwidth=90, stretch=True)
        self.tv.column('st', width=78, minwidth=68, stretch=False, anchor='center')
        sb_tv = ttk.Scrollbar(tv_f, orient='vertical', command=self.tv.yview)
        self.tv.configure(yscrollcommand=sb_tv.set)
        sb_tv.pack(side='right', fill='y')
        self.tv.pack(side='left', fill='both', expand=True)
        self.tv.bind('<<TreeviewSelect>>', self._on_sel_cue)

        # Direct edit + Manual Speaker Assignment bar (§07, §16)
        r_ed = tk.Frame(right, bg=p['main_panel_bg'], padx=6, pady=4)
        r_ed.pack(fill='x', pady=(0, 5))
        self._r_ed = r_ed
        tk.Label(r_ed, text='NV:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        cb_esp = ttk.Combobox(
            r_ed, textvariable=self.v_edit_spk, width=11,
            values=[f'SPEAKER_{i:02d}' for i in range(1, 9)] + ['SPEAKER_UNKNOWN'],
        )
        cb_esp.pack(side='left', padx=(3, 6))
        cb_esp.bind('<<ComboboxSelected>>', self._on_edit_speaker_live)
        cb_esp.bind('<Return>', self._on_edit_speaker_live)
        tk.Label(r_ed, text='Sửa:', bg=p['main_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(side='left')
        ent_ed = tk.Entry(r_ed, textvariable=self.v_edit_cue, bg=p['input_bg'], fg=p['text_primary'],
                          insertbackground=p['text_primary'], bd=0, font=('Segoe UI', -11))
        ent_ed.pack(side='left', fill='x', expand=True, padx=(4, 4), ipady=3)
        ent_ed.bind('<KeyRelease>', self._on_edit_cue_live)
        for bt_txt, bt_cmd in (('✂ Tách', self._split_selected_cue), ('⊕ Gộp', self._merge_selected_with_next), ('↺ Gốc', self._restore_selected_cue)):
            tk.Button(
                r_ed, text=bt_txt, command=bt_cmd, bg=p['card_bg'], fg=p['text_secondary'],
                bd=0, highlightthickness=1, highlightbackground=p['border_secondary'],
                padx=5, pady=2, cursor='hand2', font=('Segoe UI Semibold', -9),
            ).pack(side='left', padx=(2, 0))

        # Progress & Post-STT Summary Card (§15, §16)
        self.done_card = tk.Frame(right, bg=p['accent_bg'], padx=10, pady=6,
                                  highlightthickness=1, highlightbackground=p['status_ok'])
        self.done_card.pack(fill='x', pady=(0, 4))
        r_dc = tk.Frame(self.done_card, bg=p['accent_bg']); r_dc.pack(fill='x')
        self.done_title = tk.Label(r_dc, text='Sẵn sàng bóc phụ đề thông minh (8 bước)', bg=p['accent_bg'], fg=p['text_primary'],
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

    def _on_left_wheel(self, event):
        try:
            self._left_cv.yview_scroll(int(-1 * (event.delta / 120)), 'units')
        except Exception:
            pass

    def _toggle_adv(self):
        self._adv_open = not self._adv_open
        self.btn_adv.configure(text=('▾  Thiết lập nâng cao (VAD / CPS / Nhân vật / Pass 3)' if self._adv_open else '▸  Thiết lập nâng cao (VAD / CPS / Nhân vật / Pass 3)'))
        if self._adv_open:
            self.adv_frame.pack(fill='x', after=self.btn_adv, pady=(2, 4))
        else:
            self.adv_frame.pack_forget()

    def _select_speed_mode(self, mode_lbl):
        self.v_speed_mode.set(mode_lbl)
        if mode_lbl == 'Nhanh':
            self.v_pass3.set(False)
            self.v_ocr_check.set(False)
        elif mode_lbl == 'Cân bằng':
            self.v_pass3.set(False)
            self.v_ocr_check.set(True)
        else:
            self.v_pass3.set(True)
            self.v_ocr_check.set(True)
        self._refresh_mode_pills()

    def _refresh_mode_pills(self):
        p = self.tm.colors
        cur = self.v_speed_mode.get()
        for k, b in self._mode_btns.items():
            if not b.winfo_exists():
                continue
            if k == cur:
                b.configure(bg=p['accent'], fg=p['active_button_text'], highlightbackground=p['accent'])
            else:
                b.configure(bg=p['card_bg'], fg=p['text_primary'], highlightbackground=p['border_primary'])

    def _set_filter_mode(self, fkey):
        self._filter_mode = fkey
        self._refresh_filter_pills()
        self._refresh_sub_list(force=True)

    def _refresh_filter_pills(self):
        p = self.tm.colors
        for k, b in self._filter_btns.items():
            if not b.winfo_exists():
                continue
            if k == self._filter_mode:
                b.configure(bg=p['accent'], fg=p['active_button_text'], highlightbackground=p['accent'])
            else:
                b.configure(bg=p['card_bg'], fg=p['text_secondary'], highlightbackground=p['border_secondary'])

    def _update_model_ready_badge(self):
        if not hasattr(self, 'model_ready_lbl') or not self.model_ready_lbl.winfo_exists():
            return
        p = self.tm.colors
        mod = self._selected_model()
        eng = self.v_engine.get()
        is_local = 'Cloud' not in eng
        loc_tag = '● Local Offline' if is_local else '● Cloud API'
        if mod and mod.get('ready'):
            self.model_ready_lbl.configure(text=f"● Model sẵn sàng ({mod['name']})     {loc_tag}", fg=p['status_ok'])
        else:
            st_txt = mod.get('status', 'Chưa tải model') if mod else 'Chưa chọn model'
            self.model_ready_lbl.configure(text=f"⚠ {st_txt}     {loc_tag}", fg=p['status_warn'])

    def _open_model_manager(self):
        try:
            if hasattr(self.ui, 'open_system_center'):
                self.ui.open_system_center()
                return
            import system_center_dialog as SCD
            SCD.open_system_center(self.ui)
        except Exception as exc:
            mb.showinfo('Quản lý Model', f'Vào Trung tâm Hệ thống → Model AI để tải thêm model STT.\n({exc})', parent=self)

    def _apply_tv_style(self):
        p = self.tm.colors
        st = ttk.Style(self)
        try:
            st.theme_use('clam')
        except Exception:
            pass
        st.configure('DMStt.Treeview', background=p['main_panel_bg'], fieldbackground=p['main_panel_bg'],
                     foreground=p['text_primary'], borderwidth=0, rowheight=25, font=('Segoe UI', -11))
        st.map('DMStt.Treeview', background=[('selected', p['accent_bg'])], foreground=[('selected', p['text_primary'])])
        st.configure('DMStt.Treeview.Heading', background=p['secondary_panel_bg'], foreground=p['text_secondary'],
                     relief='flat', font=('Segoe UI Semibold', -10))

    def _schedule_waveform_draw(self, delay_ms=30):
        if getattr(self, '_wave_timer', None):
            try:
                self.after_cancel(self._wave_timer)
            except Exception:
                pass
        self._wave_timer = self.after(delay_ms, self._draw_waveform)

    def _draw_waveform(self):
        self._wave_timer = None
        if not self.winfo_exists():
            return
        cv = self.wave_cv
        cv.delete('all')
        w = max(120, cv.winfo_width())
        h = max(36, cv.winfo_height())
        p = self.tm.colors
        acc = p['accent']
        cv.create_line(0, h // 2, w, h // 2, fill=p['divider'], width=1)
        raw_peaks = getattr(self.ui, 'wave', None)
        if isinstance(raw_peaks, dict):
            raw_peaks = raw_peaks.get(self.ui.m.get('file', ''))
        peaks = raw_peaks if (raw_peaks is not None and len(raw_peaks) > 0) else None
        n_bars = max(40, min(140, w // 4))
        for i in range(n_bars):
            x = int(i * (w / n_bars)) + 2
            amp = 0.25
            if peaks is not None:
                try:
                    item = peaks[int(i * len(peaks) / n_bars)]
                    val = max((abs(float(v)) for v in item), default=0.1) if isinstance(item, (tuple, list)) else abs(float(item))
                    amp = min(1.0, max(0.08, val / 32768.0 if val > 1.5 else val))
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
        AIR.ProgressManager.append_bounded_log(self.log_box, msg, max_lines=350)

    @staticmethod
    def _cue_status_badge(c):
        st = c.get('stt_status', 'ok')
        if st == 'review':
            return '⚠ Kiểm tra'
        if c.get('recovered'):
            return '↺ Khôi phục'
        if c.get('is_short') or (int(c.get('b', 0)) - int(c.get('a', 0))) < 1000:
            return '⚡ Ngắn'
        return '✓ OK'

    @staticmethod
    def _cue_source_badge(c):
        sk = (c.get('source_kind') or 'stt').lower()
        if sk == 'embedded_sub':
            return 'Track'
        if sk == 'ocr':
            return 'OCR'
        if sk == 'hybrid':
            return 'OCR+STT'
        return 'STT'

    def _refresh_sub_list(self, force=False):
        if getattr(self, '_tv_insert_after', None):
            try:
                self.after_cancel(self._tv_insert_after)
            except Exception:
                pass
            self._tv_insert_after = None
        cues = C.subtitles(self.ui.m, self.v_track.get())
        flt = getattr(self, '_filter_mode', 'all')
        sig = (self.v_track.get(), flt, len(cues), cues[0]['id'] if cues else '', cues[-1]['id'] if cues else '', cues[0].get('text', '')[:16] if cues else '')
        if (not force) and sig == self._last_sub_sig:
            return
        self._last_sub_sig = sig
        self.tv.delete(*self.tv.get_children())
        rev_n = sum(1 for c in cues if c.get('stt_status') == 'review')
        self.cnt_badge.configure(text=f'{len(cues)} dòng' + (f' • ⚠ {rev_n} cần kiểm tra' if rev_n else ''))
        if not cues:
            return

        shown = []
        for idx0, c in enumerate(cues, 1):
            if flt == 'review' and c.get('stt_status') != 'review':
                continue
            if flt == 'missing' and not (not (c.get('text') or '').strip() or c.get('unresolved_speech_gap')):
                continue
            if flt == 'recovered' and not c.get('recovered'):
                continue
            shown.append((idx0, c))

        def _row_vals(idx0, c):
            spk = c.get('speaker_id') or c.get('role') or 'SPEAKER_01'
            txt = (c.get('text') or '').replace('\n', ' ')[:90]
            if not txt and c.get('stt_status') == 'review':
                txt = '[Vùng có tiếng nói — nhấn để nghe & nhập]'
            ocr_t = (c.get('raw_ocr_text') or '').replace('\n', ' ')[:60]
            if not ocr_t:
                ocr_t = '—' if self._cue_source_badge(c) == 'STT' else self._cue_source_badge(c)
            tc_s = f'{_fmt_tc(c["a"])[:-2]}–{_fmt_tc(c["b"])[:-2]}'
            return (str(idx0), tc_s, spk, txt, ocr_t, self._cue_status_badge(c))

        for idx0, c in shown[:80]:
            self.tv.insert('', 'end', iid=c['id'], values=_row_vals(idx0, c))
        if len(shown) > 80:
            rem = shown[80:]
            idx = [0]
            def _step():
                if not self.winfo_exists() or self._last_sub_sig != sig:
                    return
                end_i = min(len(rem), idx[0] + 150)
                for i0, c in rem[idx[0]:end_i]:
                    if not self.tv.exists(c['id']):
                        self.tv.insert('', 'end', iid=c['id'], values=_row_vals(i0, c))
                idx[0] = end_i
                if idx[0] < len(rem):
                    self._tv_insert_after = self.after(1, _step)
                else:
                    self._tv_insert_after = None
            self._tv_insert_after = self.after(1, _step)

    def _on_sel_cue(self, _e=None):
        sel = self.tv.selection()
        if not sel:
            return
        self._sel_cue_id = sel[0]
        c = next((x for x in C.subtitles(self.ui.m, self.v_track.get()) if x['id'] == self._sel_cue_id), None)
        if c:
            self.v_edit_cue.set(c.get('text', ''))
            self.v_edit_spk.set(c.get('speaker_id') or c.get('role') or 'SPEAKER_01')
            if hasattr(self.ui, 'seek'):
                try:
                    self.ui.seek(c['a'])
                except Exception:
                    self.ui.at = c['a']
            else:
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
            if nt.strip():
                c['stt_status'] = 'ok'
            if self.tv.exists(c['id']):
                spk = c.get('speaker_id') or c.get('role') or 'SPEAKER_01'
                cur_v = self.tv.item(c['id'], 'values')
                idx_s = cur_v[0] if cur_v else ''
                ocr_s = cur_v[4] if len(cur_v) > 4 else '—'
                tc_s = f'{_fmt_tc(c["a"])[:-2]}–{_fmt_tc(c["b"])[:-2]}'
                self.tv.item(c['id'], values=(idx_s, tc_s, spk, nt[:90], ocr_s, self._cue_status_badge(c)))
            if hasattr(self.ui, '_update_tl_clip_label_inplace'):
                self.ui._update_tl_clip_label_inplace(c)

    def _on_edit_speaker_live(self, _e=None):
        if not self._sel_cue_id:
            return
        c = next((x for x in C.subtitles(self.ui.m, self.v_track.get()) if x['id'] == self._sel_cue_id), None)
        if c:
            nsp = self.v_edit_spk.get().strip() or 'SPEAKER_01'
            c['speaker_id'] = nsp
            c['role'] = nsp
            c['manual'] = True
            if self.tv.exists(c['id']):
                cur_v = self.tv.item(c['id'], 'values')
                idx_s = cur_v[0] if cur_v else ''
                ocr_s = cur_v[4] if len(cur_v) > 4 else '—'
                tc_s = f'{_fmt_tc(c["a"])[:-2]}–{_fmt_tc(c["b"])[:-2]}'
                self.tv.item(c['id'], values=(idx_s, tc_s, nsp, (c.get('text') or '')[:90], ocr_s, self._cue_status_badge(c)))

    def _split_selected_cue(self):
        """Split selected subtitle clip into two at midpoint (atomic Undo, §16)."""
        if not self._sel_cue_id:
            return
        trk = self.v_track.get()
        c = next((x for x in C.subtitles(self.ui.m, trk) if x['id'] == self._sel_cue_id), None)
        if not c or (int(c['b']) - int(c['a'])) < 240:
            return
        txt = (c.get('text') or '').strip()
        mid_t = (int(c['a']) + int(c['b'])) // 2
        if ' ' in txt:
            toks = txt.split(' ')
            h = max(1, len(toks) // 2)
            t1, t2 = ' '.join(toks[:h]), ' '.join(toks[h:])
        else:
            h = max(1, len(txt) // 2)
            t1, t2 = txt[:h], txt[h:]
        self.ui.mark()
        old_b = int(c['b'])
        c['b'] = mid_t
        c['text'] = t1
        c['manual'] = True
        nc = C.clip(
            trk, mid_t, old_b, t2 or t1,
            role=c.get('role', 'SPEAKER_01'), speaker_id=c.get('speaker_id', 'SPEAKER_01'),
            raw_text=t2 or t1, raw_asr_text=t2 or t1, raw_ocr_text=c.get('raw_ocr_text', ''),
            stt_status='ok', manual=True,
        )
        self.ui.m['clips'].append(nc)
        self._refresh_sub_list(force=True)
        if hasattr(self.ui, 'commit_ai_batch'):
            self.ui.commit_ai_batch(tracks_changed=[trk], preserve_playhead=True, keep_player_running=True)

    def _merge_selected_with_next(self):
        """Merge selected subtitle clip with the immediate next clip on the same track (atomic Undo, §16)."""
        if not self._sel_cue_id:
            return
        trk = self.v_track.get()
        cues = C.subtitles(self.ui.m, trk)
        idx = next((i for i, x in enumerate(cues) if x['id'] == self._sel_cue_id), -1)
        if idx < 0 or idx + 1 >= len(cues):
            return
        c1, c2 = cues[idx], cues[idx + 1]
        self.ui.mark()
        sep = '' if SSE.is_cjk_text(c1.get('text', '')) else ' '
        c1['b'] = max(int(c1['b']), int(c2['b']))
        c1['text'] = ((c1.get('text') or '').strip() + sep + (c2.get('text') or '').strip()).strip()
        c1['manual'] = True
        if c2 in self.ui.m['clips']:
            self.ui.m['clips'].remove(c2)
        self._refresh_sub_list(force=True)
        if hasattr(self.ui, 'commit_ai_batch'):
            self.ui.commit_ai_batch(tracks_changed=[trk], preserve_playhead=True, keep_player_running=True)

    def _restore_selected_cue(self):
        """Restore selected cue back to its original raw_asr_text / raw_text before manual edits (§16)."""
        if not self._sel_cue_id:
            return
        trk = self.v_track.get()
        c = next((x for x in C.subtitles(self.ui.m, trk) if x['id'] == self._sel_cue_id), None)
        if not c:
            return
        orig = (c.get('raw_asr_text') or c.get('raw_text') or '').strip()
        if not orig:
            return
        self.ui.mark()
        c['text'] = orig
        c['manual'] = False
        self.v_edit_cue.set(orig)
        self._refresh_sub_list(force=True)
        if hasattr(self.ui, '_update_tl_clip_label_inplace'):
            self.ui._update_tl_clip_label_inplace(c)

    # =========================================================================
    # SINGLE-CUE & SUSPICIOUS-REGION RE-TRANSCRIBE (§09, §15, §16)
    # =========================================================================
    def _audit_all_subtitles(self):
        """Instant SubtitleQualityValidator scan on target track (detects 25s 1-char clips, gaps, overlaps)."""
        anoms = self._SS.scan_track_anomalies(self.ui.m, track=self.v_track.get())
        self._refresh_sub_list(force=True)
        if anoms:
            if hasattr(self, 'btn_scan_missing'):
                self.btn_scan_missing.configure(text=f'↻ Quét lại {len(anoms)} vùng')
            self.done_title.configure(text=f'⚠ Phát hiện {len(anoms)} vùng phụ đề bất thường cần quét lại', fg=self.tm.colors['status_warn'])
            self._log(f'⚠ Kiểm tra toàn bộ: phát hiện {len(anoms)} vùng bất thường (VD: {anoms[0]["reason"]}).')
        else:
            if hasattr(self, 'btn_scan_missing'):
                self.btn_scan_missing.configure(text='✓ Không có lỗi')
            self.done_title.configure(text='✓ Kiểm tra toàn bộ: Không phát hiện câu bất thường', fg=self.tm.colors['status_ok'])

    def _rerun_selected_cue(self):
        if self._retranscribing or (self.runner and self.runner.running):
            return
        if not self._sel_cue_id:
            mb.showinfo('Chưa chọn câu', 'Hãy chọn một câu phụ đề trong danh sách để chạy lại.', parent=self)
            return
        c = next((x for x in C.subtitles(self.ui.m, self.v_track.get()) if x['id'] == self._sel_cue_id), None)
        if c is None:
            return
        self._run_region_retranscribe([c])

    def _rerun_suspicious_regions(self):
        if self._retranscribing or (self.runner and self.runner.running):
            return
        cues = [c for c in C.subtitles(self.ui.m, self.v_track.get()) if c.get('stt_status') == 'review']
        unc_list = (self.last_report or {}).get('uncovered_vad_list') or []
        for u in unc_list:
            ua, ub = int(u.get('start_ms', 0)), int(u.get('end_ms', 0))
            if ub <= ua:
                continue
            if not any(int(c.get('source_start', c['a'])) <= ub and ua <= int(c.get('source_end', c['b'])) for c in cues):
                cues.append({'id': f'__unc_{ua}_{ub}', 'a': ua, 'b': ub, 'source_start': ua, 'source_end': ub, 'text': '', '_virtual_gap': True})
        if not cues:
            mb.showinfo('Không có vùng nghi ngờ', 'Tất cả phụ đề hiện tại đã đạt trạng thái OK.', parent=self)
            return
        self._run_region_retranscribe(cues)

    def _undo_stt_action(self):
        if hasattr(self.ui, 'undo'):
            self.ui.undo()
            self._refresh_sub_list(force=True)
            self._sync_live_summary_card()

    def _sync_live_summary_card(self):
        """Recompute ALL badges, stats bar, and summary card directly from live S1 so counts NEVER diverge (§07)."""
        if not self.winfo_exists():
            return
        trk = (self.last_report or {}).get('track') or self.v_track.get()
        usum = SRE.compute_live_track_summary(self.ui.m, trk, self.last_report)
        if isinstance(self.last_report, dict):
            self.last_report['unified_summary'] = usum
            self.last_report['total'] = usum['total_cues']
            self.last_report['review'] = usum['review_cues']
            self.last_report['recovered_count'] = usum['recovered_count']
            self.last_report['uncovered_regions'] = usum['uncovered_regions']
            self.last_report['uncovered_vad_list'] = usum['remaining_uncovered_list']

        tot = usum['total_cues']
        rev = usum['review_cues']
        unc = usum['uncovered_regions']
        rec = usum['recovered_count']
        sh1 = usum['short_under_1s']
        sh05 = usum['short_under_05s']
        vad_n = usum['vad_regions']
        spk_n = usum['speaker_count']
        el = usum['elapsed_s']
        dur_ms = int((self.last_report or {}).get('total_dur_ms', self.ui.m.get('dur', 0)))
        spd_x = float((self.last_report or {}).get('speed_x', 0.0))
        mod_ran = usum['model_name'] or (self.last_report or {}).get('model', '')
        dev_ran = usum['actual_device'] or self.v_device.get()
        has_issues = usum['has_issues']

        self.cnt_badge.configure(text=f'{tot} dòng' + (f' • ⚠ {rev} cần kiểm tra' if rev else ''))
        self.stats_lbl.configure(
            text=f"{_fmt_dur_short(dur_ms)} • {tot} câu • Ngắn: {sh1} • Khôi phục: {rec} • Kiểm tra: {rev} • Thiếu: {unc}"
        )
        self.done_title.configure(
            text=usum['status_headline'],
            fg=(self.tm.colors['status_ok'] if not has_issues else self.tm.colors['status_warn']),
        )
        self.done_body.configure(text=(
            f"Thời lượng: {_fmt_dur_short(dur_ms)}  •  Tổng S1: {tot} câu (ban đầu: {usum['initial_total']})  •  Xử lý: {el:.1f}s ({spd_x:.1f}×)\n"
            f"Câu <1s: {sh1} (dưới 0.5s: {sh05})  •  Vùng thoại VAD: {vad_n}  •  Đã khôi phục: {rec}/{usum['total_suspicious']} ({usum['recovery_pct']:.0f}%)\n"
            f"Nhân vật: {spk_n}  •  Cần kiểm tra: {rev}  •  Vùng thiếu: {unc}  •  Model: {mod_ran} ({dev_ran})"
        ))
        if hasattr(self, 'btn_scan_missing') and self.btn_scan_missing.winfo_exists():
            if has_issues:
                self.btn_scan_missing.configure(text=f'↻ Khôi phục ({rev + unc} vùng)')
            else:
                self.btn_scan_missing.configure(text='✓ Đã xác minh hết')

    def _run_region_retranscribe(self, target_cues):
        wav_path = (self.last_report or {}).get('wav_path', '')
        mod = self._selected_model()
        if not mod or not mod['ready'] or self.v_engine.get() != 'Faster-Whisper (Local)':
            mb.showwarning('Model chưa sẵn sàng', 'Chức năng khôi phục cần Faster-Whisper (Local) sẵn sàng.', parent=self)
            return
        if not wav_path or not Path(wav_path).is_file():
            mb.showwarning('Chưa có cache âm thanh', 'Hãy chạy bóc phụ đề ít nhất một lần để tạo âm thanh 16kHz.', parent=self)
            return
        self._retranscribing = True
        self._rec_gen += 1
        my_gen = self._rec_gen
        self._rec_cancel_ev.clear()
        session_file = self.ui.m.get('file', '')
        video_id = SSE.compute_video_id(session_file)
        lang_code = dict(self._SS.LANGUAGES).get(self.v_lang.get(), 'auto')
        dev = self.v_device.get()
        allow_t3 = (self.v_speed_mode.get() in ('Chính xác cao', 'Chính xác') or bool(self.v_pass3.get()))
        self.done_title.configure(text=f'↻ Đang khôi phục {len(target_cues)} vùng bằng {mod["name"]}…', fg=self.tm.colors['accent'])

        def _bg():
            results_batch = []  # (old_clip, tier_res)
            for idx_c, c in enumerate(target_cues, 1):
                if self._rec_cancel_ev.is_set() or my_gen != self._rec_gen:
                    break
                sa = int(c.get('source_start', c['a']))
                sb = int(c.get('source_end', c['b']))
                t_res = SRE.run_3tier_region_recovery(
                    self.ui, mod['path'], mod['name'], dev, wav_path, sa, sb,
                    lang_code=lang_code, allow_tier3=allow_t3, cancel_ev=self._rec_cancel_ev,
                )
                results_batch.append((c, t_res))
                self.ui.q.put(lambda k=idx_c, tot=len(target_cues): self.btn_scan_missing.configure(text=f'Đang khôi phục {k}/{tot}') if (self.winfo_exists() and hasattr(self, 'btn_scan_missing')) else None)

            def _done_ui():
                self._retranscribing = False
                if not self.winfo_exists() or my_gen != self._rec_gen:
                    return
                # Stale-video guard (§09)
                if session_file and self.ui.m.get('file', '') != session_file:
                    self._log('⚠ Video đã đổi trong lúc khôi phục — hủy ghi kết quả cũ.')
                    return
                verified_cnt = 0
                failed_reasons = []
                trk = self.v_track.get()
                tot_dur = int(self.ui.m.get('dur', 0))
                if any(r.get('segments') for _, r in results_batch):
                    self.ui.mark()  # Single atomic Undo step!
                    for old_c, t_res in results_batch:
                        if t_res.get('segments'):
                            tx = SRE.apply_verified_recovery_transaction(
                                self.ui.m, trk, old_c, t_res['segments'],
                                video_id=video_id, total_dur_ms=tot_dur,
                            )
                            if tx['status'] == SRE.RecoveryStatus.VERIFIED.value:
                                verified_cnt += 1
                            elif tx.get('failure_reason'):
                                failed_reasons.append(tx['failure_reason'])
                        elif t_res.get('failure_reason'):
                            failed_reasons.append(t_res['failure_reason'])

                self._refresh_sub_list(force=True)
                if hasattr(self.ui, 'commit_ai_batch'):
                    self.ui.commit_ai_batch(tracks_changed=[trk], preserve_playhead=True, keep_player_running=True)
                # Unified live recompute from S1 so Table == Core Data == Timeline == Report (§07)!
                self._sync_live_summary_card()
                reason_tail = f' (Chưa phục hồi: {failed_reasons[0]})' if failed_reasons and verified_cnt < len(target_cues) else ''
                self._log(f'✓ Khôi phục 3 cấp ({mod["name"]}): xác minh {verified_cnt}/{len(target_cues)} vùng trên S1.{reason_tail}')

            self.ui.q.put(_done_ui)

        threading.Thread(target=_bg, name='tunvn_stt_retranscribe', daemon=True).start()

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
            src_in, spd, cid = int(c.get('in', c.get('offset', 0))), float(c.get('speed', 1.0)), c['id']
        elif sc == 'Vùng In/Out' and m.get('out', 0) > m.get('in', 0):
            tl_a, tl_b, src_in, spd, cid = int(m['in']), int(m['out']), int(m['in']), 1.0, ''
        else:
            tl_a, tl_b, src_in, spd, cid = 0, dur, 0, 1.0, ''
        return src, tl_a, tl_b, src_in, max(100, round((tl_b - tl_a) * spd)), spd, cid

    def _refresh_source_info(self, async_probe=True):
        src, tl_a, tl_b, _sin, _sdur, spd, _cid = self._resolve_source_and_range()
        self.range_lbl.configure(text=f'{E.stamp(tl_a)} → {E.stamp(tl_b)} ({spd:g}×)')
        if not src:
            self.meta_lbl.configure(text='Chưa có video/audio nguồn.', fg=self.tm.colors['text_muted'])
            return
        p_obj = Path(src)
        cached = None
        try:
            st = p_obj.stat()
            cached = AIR.GLOBAL_CACHE.get(f'stt_probe:{p_obj.resolve()}|{st.st_size}|{st.st_mtime_ns}')
        except Exception:
            pass
        if cached is not None:
            self._apply_source_meta(cached)
            return
        if not async_probe:
            self._apply_source_meta(self._SS.probe_audio_metadata(src))
            return
        self.meta_lbl.configure(text=f'{p_obj.name} • Đang kiểm tra luồng âm thanh…', fg=self.tm.colors['text_muted'])
        self._probe_gen += 1
        gen = self._probe_gen
        rt = AIR.get_runtime(self.ui)
        def _bg():
            meta = self._SS.probe_audio_metadata(src)
            self.ui.q.put(lambda m=meta, g=gen: self._apply_source_meta(m) if (self.winfo_exists() and g == self._probe_gen) else None)
        rt.pool.submit_probe(_bg)

    def _apply_source_meta(self, meta):
        if not self.winfo_exists():
            return
        if not meta.get('ok'):
            self.meta_lbl.configure(text=f"⚠ {meta.get('error', 'Không đọc được audio')}", fg=self.tm.colors['status_err'])
        else:
            s0 = meta['streams'][0]
            vfr_tag = ' • VFR' if meta.get('is_vfr') else ''
            self.meta_lbl.configure(
                text=f"{meta['name']} • {E.stamp(meta['dur_ms'])} • {s0['codec'].upper()} {s0['sample_rate']}Hz{vfr_tag}",
                fg=self.tm.colors['text_muted'],
            )

    def _refresh_models(self, async_scan=False):
        eng = self.v_engine.get()
        cached = AIR.GLOBAL_CACHE.get(f'stt_models:{eng}')
        if cached is not None:
            self._apply_models_list([dict(x) for x in cached])
            return
        if not async_scan:
            self._apply_models_list(self._SS.discover_models(eng, self.ui))
            return
        self._model_gen += 1
        gen = self._model_gen
        if not self.v_model.get():
            self.v_model.set('Đang kiểm tra model…')
        rt = AIR.get_runtime(self.ui)
        def _bg():
            ml = self._SS.discover_models(eng, self.ui)
            self.ui.q.put(lambda lst=ml, g=gen: self._apply_models_list(lst) if (self.winfo_exists() and g == self._model_gen) else None)
        rt.pool.submit_probe(_bg)

    def _apply_models_list(self, ml):
        if not self.winfo_exists():
            return
        self._models_list = ml or []
        labels = [m['label'] for m in self._models_list]
        self.cb_mod['values'] = labels
        cur = self.v_model.get()
        if cur in labels:
            self._update_model_ready_badge()
            return
        saved_m = self.prefs.get('model') or ''
        pick = next((m['label'] for m in self._models_list if (m['name'] == cur or (cur and cur.startswith(m['name']))) and m['ready']), None)
        if not pick and saved_m:
            pick = next((m['label'] for m in self._models_list if m['name'] == saved_m and m['ready']), None)
        if not pick:
            pick = next((m['label'] for m in self._models_list if m['ready']), labels[0] if labels else '')
        self.v_model.set(pick)
        self._update_model_ready_badge()

    def _selected_model(self):
        """Strict model resolution: NEVER silently substitutes a different model than what the user selected (§01)."""
        lbl = (self.v_model.get() or '').strip()
        if not self._models_list:
            self._models_list = self._SS.discover_models(self.v_engine.get(), self.ui)
        hit = next((m for m in self._models_list if m['label'] == lbl or m['name'] == lbl), None)
        if hit is None and lbl:
            hit = next((m for m in self._models_list if m['name'] and lbl.startswith(m['name'])), None)
        if hit is None and not lbl:
            hit = next((m for m in self._models_list if m.get('ready')), None)
        return hit

    def _sync_pause_btn_label(self):
        btn = getattr(self, '_btn_pause', None)
        if btn is not None and btn.winfo_exists() and self.runner:
            paused = bool(getattr(self.runner, 'pause_ev', None) and self.runner.pause_ev.is_set())
            btn.configure(text=('▶ Tiếp tục' if paused else '⏸ Tạm dừng'))
            p = self.tm.colors
            if paused:
                self.state_badge.configure(text='● Đang tạm dừng', bg=p['card_bg'], fg=p['status_warn'])
            else:
                self.state_badge.configure(text='● Đang bóc…', bg=p['accent_bg'], fg=p['accent'])

    def toggle_pause_stt(self):
        if not (self.runner and self.runner.running):
            return
        paused = self.runner.toggle_pause()
        self.job_state = AIR.JobState.PAUSED if paused else AIR.JobState.RUNNING
        self._sync_pause_btn_label()
        self.done_title.configure(
            text=('⏸ Đang tạm dừng bóc phụ đề…' if paused else '▶ Đang tiếp tục bóc phụ đề…'),
            fg=self.tm.colors['status_warn'] if paused else self.tm.colors['text_primary'],
        )

    def _set_state(self, st):
        self.state = st
        self._btn_pause = None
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
                padx=14, pady=8, cursor='hand2', font=('Segoe UI Semibold', -11),
            )
            b.pack(side='left', padx=(6, 0))
            return b

        badge_map = {
            'idle': ('● Sẵn sàng', p['accent_bg'], p['status_ok']),
            'running': ('● Đang bóc…', p['accent_bg'], p['accent']),
            'paused': ('● Đang tạm dừng', p['card_bg'], p['status_warn']),
            'stopped': ('● Đã dừng', p['card_bg'], p['status_warn']),
            'done': ('● Hoàn tất', p['accent_bg'], p['status_ok']),
            'partial': ('● Cần kiểm tra', p['card_bg'], p['status_warn']),
            'failed': ('● Thất bại', p['card_bg'], p['status_err']),
        }
        bt, bbg, bfg = badge_map.get(st, badge_map['idle'])
        self.state_badge.configure(text=bt, bg=bbg, fg=bfg)

        if st == 'idle':
            mk('Đóng', self._on_close_btn)
            mk('▶  Bắt đầu bóc phụ đề', self.start_stt, accent=True)
        elif st in ('running', 'paused'):
            mk('Thu nhỏ chạy nền', self._minimize_to_background)
            paused = (st == 'paused') or bool(self.runner and getattr(self.runner, 'pause_ev', None) and self.runner.pause_ev.is_set())
            self._btn_pause = mk('▶ Tiếp tục' if paused else '⏸ Tạm dừng', self.toggle_pause_stt, outline=True)
            mk('Dừng', self.stop_stt, danger=True)
        elif st == 'done':
            trk = (self.last_report or {}).get('track') or self.v_track.get()
            n_real = len(C.subtitles(self.ui.m, trk)) or int((self.last_report or {}).get('added', 0))
            mk('Đóng', self._on_close_btn)
            mk('↻ Bóc lại toàn bộ', self._reboc_all, outline=True)
            mk(f'Dịch toàn bộ {n_real} dòng', self._open_translate_after_stt, accent=True)
        elif st == 'partial':
            mk('Đóng', self._on_close_btn)
            mk('↻ Quét lại vùng nghi ngờ', self._rerun_suspicious_regions, outline=True)
            mk('Dịch toàn bộ', self._open_translate_after_stt, accent=True)
        else:
            mk('Đóng', self._on_close_btn)
            mk('Chạy lại lỗi' if st == 'failed' else 'Thử lại', self.start_stt, accent=True)

    def _minimize_to_background(self):
        self.withdraw()
        self.ui.status('STT đang chạy nền — nhấn Bóc phụ đề để mở lại')

    def _reboc_all(self):
        self.v_conflict.set(self._SS.CONFLICT_MODES[1])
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

    @staticmethod
    def _safe_float(val, default, lo, hi):
        try:
            return max(lo, min(hi, float(val)))
        except Exception:
            return default

    @staticmethod
    def _safe_int(val, default, lo, hi):
        try:
            return max(lo, min(hi, int(float(val))))
        except Exception:
            return default

    def start_stt(self):
        rt = AIR.get_runtime(self.ui)
        if (self.runner and self.runner.running) or rt.is_running('stt'):
            return
        src, tl_a, tl_b, src_in, src_dur, spd, cid = self._resolve_source_and_range()
        if not src:
            mb.showwarning('Thiếu nguồn', 'Hãy mở video hoặc chọn tệp audio/video trước.', parent=self)
            return
        src_mode = self.v_source_mode.get()
        needs_asr_model = src_mode not in (self._SS.SOURCE_MODES[2], self._SS.SOURCE_MODES[4])
        mod = self._selected_model()
        if needs_asr_model and (not mod or not mod['ready']):
            mb.showwarning('Model chưa sẵn sàng', f"Model đang chọn chưa sẵn sàng ({mod['status'] if mod else 'Chưa chọn'}).\nHãy nhấn '⬇ Tải model' hoặc chọn model đã sẵn sàng.", parent=self)
            return
        mod_name = mod['name'] if mod else ''
        mod_path = mod['path'] if mod else ''

        vad_th = self._safe_float(self.v_vad_thresh.get(), 0.35, 0.15, 0.75)
        min_sp = self._safe_int(self.v_min_speech.get(), 100, 40, 500)
        min_sil = self._safe_int(self.v_min_sil.get(), 200, 60, 1000)
        sp_pad = self._safe_int(self.v_speech_pad.get(), 250, 30, 500)
        mc_vi = self._safe_int(self.v_max_chars_vi.get(), 38, 20, 80)
        mc_cjk = self._safe_int(self.v_max_chars_cjk.get(), 14, 8, 40)
        cps_vi = self._safe_float(self.v_target_cps.get(), 18.0, 10.0, 35.0)

        if self.v_save_def.get():
            self._SS.save_stt_prefs({
                'source_mode': src_mode,
                'language': self.v_lang.get(), 'engine': self.v_engine.get(), 'model': mod_name,
                'device': self.v_device.get(), 'speed_mode': self.v_speed_mode.get(),
                'target_track': self.v_track.get(), 'conflict_mode': self.v_conflict.get(),
                'short_dialogue': bool(self.v_short_dialogue.get()),
                'word_timestamps': bool(self.v_word_ts.get()),
                'smart_segmentation': bool(self.v_smart_seg.get()),
                'missing_speech_recovery': bool(self.v_missing_rec.get()),
                'protect_interjections': bool(self.v_protect_interj.get()),
                'clean_stt': bool(self.v_clean.get()),
                'deduplicate': bool(self.v_dedup.get()),
                'check_timestamps': bool(self.v_check_ts.get()),
                'protect_manual': bool(self.v_protect_manual.get()),
                'speaker_diarization': bool(self.v_speaker_diar.get()),
                'speaker_mode': self.v_speaker_mode.get(),
                'audio_optimize': bool(self.v_audio_opt.get()),
                'ocr_crosscheck': bool(self.v_ocr_check.get()),
                'pass3_high_acc': bool(self.v_pass3.get()),
                'vad_threshold': vad_th, 'min_speech_ms': min_sp, 'min_silence_ms': min_sil,
                'speech_pad_ms': sp_pad, 'max_chars_vi': mc_vi, 'max_chars_cjk': mc_cjk,
                'target_cps_vi': cps_vi,
                'auto_update_timeline': bool(self.v_auto_tl.get()),
                'notify_result': bool(self.v_notify.get()),
                'save_default': True, 'auto_close': bool(self.v_auto_close.get()),
            })

        lang_code = dict(self._SS.LANGUAGES).get(self.v_lang.get(), 'auto')
        cfg = {
            'source_file': src, 'source_mode': src_mode, 'fusion_mode': self.v_fusion_mode.get(), 'stream_idx': 0,
            'tl_start_ms': tl_a, 'tl_end_ms': tl_b,
            'src_in_ms': src_in, 'src_dur_ms': src_dur, 'speed': spd,
            'source_clip_id': cid, 'lang_code': lang_code, 'engine': self.v_engine.get(),
            'model_name': mod_name, 'model_path': mod_path,
            'device': self.v_device.get(), 'speed_mode': self.v_speed_mode.get(),
            'target_track': self.v_track.get(), 'conflict_mode': self.v_conflict.get(),
            'short_dialogue': bool(self.v_short_dialogue.get()),
            'word_timestamps': bool(self.v_word_ts.get()),
            'smart_segmentation': bool(self.v_smart_seg.get()),
            'missing_speech_recovery': bool(self.v_missing_rec.get()),
            'protect_interjections': bool(self.v_protect_interj.get()),
            'clean_stt': bool(self.v_clean.get()),
            'deduplicate': bool(self.v_dedup.get()),
            'check_timestamps': bool(self.v_check_ts.get()),
            'protect_manual': bool(self.v_protect_manual.get()),
            'speaker_diarization': bool(self.v_speaker_diar.get()),
            'speaker_mode': self.v_speaker_mode.get(),
            'audio_optimize': bool(self.v_audio_opt.get()),
            'ocr_crosscheck': bool(self.v_ocr_check.get()),
            'pass3_high_acc': bool(self.v_pass3.get()),
            'vad_threshold': vad_th, 'min_speech_ms': min_sp, 'min_silence_ms': min_sil,
            'speech_pad_ms': sp_pad, 'max_chars_vi': mc_vi, 'max_chars_cjk': mc_cjk,
            'target_cps_vi': cps_vi,
            'auto_update_timeline': bool(self.v_auto_tl.get()),
        }
        self.log_box.configure(state='normal'); self.log_box.delete('1.0', 'end'); self.log_box.configure(state='disabled')
        self.pb['value'] = 2; self.pct_lbl.configure(text='2%')
        self.job_state = AIR.JobState.RUNNING
        self._set_state('running')
        self.runner = self._SS.STTJobRunner(
            self.ui, cfg,
            on_progress=self._on_progress,
            on_done=self._on_done,
            on_error=self._on_error,
            on_metrics=self._on_metrics,
        )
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
        self.done_title.configure(text=stage, fg=self.tm.colors['text_primary'])
        if log_msg:
            self._log(log_msg)

    def _on_metrics(self, m):
        if not self.winfo_exists():
            return
        proc = _fmt_dur_short(m.get('processed_ms', 0))
        tot = _fmt_dur_short(m.get('total_ms', 0))
        spd = m.get('speed_x', 0.0)
        eta = m.get('eta_s', 0.0)
        self.stats_lbl.configure(
            text=f"{proc}/{tot} • {m.get('cue_count', 0)} câu • Ngắn: {m.get('short_count', 0)} • NV: {m.get('speaker_count', 0)} • Khôi phục: {m.get('recovered_count', 0)} • {spd:.1f}x"
        )
        if eta > 0.5 and self.state == 'running':
            self.done_body.configure(text=f"Tốc độ thực tế: {spd:.2f}×  •  Còn lại dự kiến: ~{eta:.0f}s  •  Cần kiểm tra: {m.get('review_count', 0)}")

    def _on_done(self, report):
        self.last_report = report
        if not self.winfo_exists():
            return
        self.pb['value'] = 100
        self.pct_lbl.configure(text='100%')
        usum = report.get('unified_summary') or {}
        tot = int(usum.get('total_cues', report.get('total', 0)))
        added = int(report.get('added', 0))
        rev = int(usum.get('review_cues', report.get('review', 0)))
        sh1 = int(usum.get('short_under_1s', report.get('short_under_1s', 0)))
        sh05 = int(usum.get('short_under_05s', report.get('short_under_05s', 0)))
        vad_n = int(usum.get('vad_regions', report.get('vad_regions_count', 0)))
        rec_n = int(usum.get('recovered_count', report.get('recovered_count', 0)))
        spk_n = int(report.get('speaker_count', 0))
        dup_n = int(report.get('duplicates_removed', 0))
        unc_n = int(usum.get('uncovered_regions', report.get('uncovered_regions', 0)))
        has_issues = bool(usum.get('has_issues', (rev > 0 or unc_n > 0)))
        trk = report.get('track', self.v_track.get())
        el = float(report.get('elapsed', 0.0))
        spd_x = float(report.get('speed_x', 0.0))
        mod_ran = usum.get('model_name') or report.get('model', '')
        dev_ran = report.get('actual_device') or self.v_device.get()

        self.stats_lbl.configure(
            text=f"{_fmt_dur_short(report.get('total_dur_ms', 0))} • {added}/{tot} câu • Ngắn: {sh1} • NV: {spk_n} • Kiểm tra: {rev} • {spd_x:.1f}x"
        )
        status_title = usum.get('status_label') or (
            'Đã xử lý xong — Còn nội dung cần kiểm tra' if has_issues else 'Hoàn tất'
        )
        self.done_title.configure(
            text=(f'✓ TỔNG KẾT NHẬN DIỆN — {status_title}' if not has_issues else f'⚠ {status_title} ({rev} câu • {unc_n} vùng thiếu)'),
            fg=(self.tm.colors['status_ok'] if not has_issues else self.tm.colors['status_warn']),
        )
        self.done_body.configure(text=(
            f"Thời lượng: {_fmt_dur_short(report.get('total_dur_ms', 0))}  •  Tổng: {tot} câu (đã ghi {added} vào {trk})  •  Xử lý: {el:.1f}s ({spd_x:.1f}×)\n"
            f"Câu <1s: {sh1} (dưới 0.5s: {sh05})  •  Vùng thoại VAD: {vad_n}  •  Khôi phục: {rec_n}  •  Trùng đã lọc: {dup_n}\n"
            f"Nhân vật: {spk_n}  •  Cần kiểm tra: {rev}  •  Vùng thiếu: {unc_n}  •  Model: {mod_ran} ({dev_ran})"
        ))
        self._refresh_sub_list(force=True)
        self._log(f"✓ Hoàn tất trong {el:.1f}s ({spd_x:.1f}×) — Track {trk} (+{added}/{tot} câu, ngắn<1s: {sh1}, kiểm tra: {rev}, thiếu: {unc_n}, model: {mod_ran}).")

        is_clean_ok = (int(report.get('errors', 0)) == 0 and added > 0 and not has_issues)
        self._set_state('done' if (int(report.get('errors', 0)) == 0 and not has_issues) else 'partial')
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
            self._left_cv.configure(bg=p['main_panel_bg'])
            self._left_inner.configure(bg=p['main_panel_bg'])
            self._right.configure(bg=p['secondary_panel_bg'], highlightbackground=p['border_secondary'])
            self.wave_cv.configure(bg=p['app_bg'], highlightbackground=p['border_secondary'])
            self.done_card.configure(bg=p['accent_bg'], highlightbackground=p['status_ok'])
            self._draw_waveform()
            self._set_state(self.state)
        except Exception:
            pass

    def _on_close_btn(self):
        if getattr(self, '_wave_timer', None):
            try:
                self.after_cancel(self._wave_timer)
            except Exception:
                pass
            self._wave_timer = None
        if getattr(self, '_tv_insert_after', None):
            try:
                self.after_cancel(self._tv_insert_after)
            except Exception:
                pass
            self._tv_insert_after = None
        self.withdraw()
        if self.runner and self.runner.running:
            self.ui.status('STT đang chạy nền — nhấn Bóc phụ đề để mở lại')
        try:
            self.ui.r.focus_set()
        except Exception:
            pass
