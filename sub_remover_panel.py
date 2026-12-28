"""TunVN — Smart Sub Remover AI Offline Panel, Before/After Compare & Model Manager (§08, §17–§22)."""
from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

import branding_manager as BM
from modules.subtitle_remover import (
    DeviceManager,
    SubRemoverModelManager,
    SmartSubRemoverPipeline,
    SubRemoveConfig,
    find_subremover_python,
)


class SmartSubRemoverPanel(tk.Frame):
    """Compact Theme-synced Left Sidebar Panel for TunVN Smart Sub Remover (AI Offline)."""

    def __init__(self, parent, ui):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(parent, bg=p['main_panel_bg'])
        self.tm.register(self, bg='main_panel_bg')

        gpu_hint = None
        hw_mgr = getattr(ui, 'hw_mgr', None)
        if hw_mgr is not None and getattr(hw_mgr, 'has_nvidia', False) and getattr(hw_mgr, 'gpu_name', ''):
            gpu_hint = {
                'name': hw_mgr.gpu_name,
                'driver': getattr(hw_mgr, 'gpu_driver', ''),
                'vram_total_mb': int(getattr(hw_mgr, 'vram_total_mb', 0) or 0),
                'vram_free_mb': int(getattr(hw_mgr, 'vram_free_mb', 0) or 0),
            }
        self.pipe = SmartSubRemoverPipeline(probe_torch=False, gpu_hint=gpu_hint)
        self.model_mgr = self.pipe.model_mgr
        self.dev_mgr = self.pipe.dev_mgr
        self.running = False
        self._proc = None
        self._active_subtab = 'Tự động'
        self._tab_btns = {}
        self._tab_frames = {}
        self._last_boxes = []

        self._init_vars()
        self._build_ui()

    def _init_vars(self):
        self.v_method = tk.StringVar(value='Auto Smart')
        self.v_det = tk.StringVar(value='PP-OCRv4 Det (ONNX)')
        self.v_inpaint = tk.StringVar(value='STTN Det')
        self.v_device = tk.StringVar(value='Auto')
        self.v_speed = tk.StringVar(value='Cân bằng')
        self.v_sens = tk.IntVar(value=75)
        self.v_expand = tk.IntVar(value=5)
        self.v_feather = tk.IntVar(value=2)
        self.v_exp_l = tk.IntVar(value=0)
        self.v_exp_r = tk.IntVar(value=0)
        self.v_exp_t = tk.IntVar(value=0)
        self.v_exp_b = tk.IntVar(value=0)
        self.v_track = tk.BooleanVar(value=True)
        self.v_autoresize = tk.BooleanVar(value=True)
        self.v_outline = tk.BooleanVar(value=True)
        self.v_shadow = tk.BooleanVar(value=True)
        self.v_face = tk.BooleanVar(value=True)
        self.v_residual = tk.BooleanVar(value=True)
        self.v_stroke = tk.BooleanVar(value=False)
        self.v_roi_x0 = tk.IntVar(value=5)
        self.v_roi_y0 = tk.IntVar(value=72)
        self.v_roi_x1 = tk.IntVar(value=95)
        self.v_roi_y1 = tk.IntVar(value=96)
        self.v_b1_on = tk.BooleanVar(value=bool(self.ui.m.get('sub_remover_enabled', False)))

    def _build_ui(self):
        p = self.tm.colors
        # Header
        hdr = tk.Frame(self, bg=p['main_panel_bg'])
        self.tm.register(hdr, bg='main_panel_bg')
        hdr.pack(fill='x', padx=10, pady=(8, 4))
        tk.Label(hdr, text='XÓA PHỤ ĐỀ AI (OFFLINE)', bg=p['main_panel_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -12)).pack(side='left')
        b_mgr = tk.Button(hdr, text='Quản lý Model', command=self.open_model_manager,
                          bg=p['card_bg'], fg=p['accent'], bd=0, padx=7, pady=2, cursor='hand2', font=('Segoe UI Semibold', -9))
        self.tm.register(b_mgr, bg='card_bg', fg='accent')
        b_mgr.pack(side='right')

        # Hardware badge
        hw_lbl = tk.Label(self, text=self.dev_mgr.summary_text(), bg=p['card_bg'], fg=p['text_secondary'],
                          font=('Segoe UI', -9), anchor='w', padx=8, pady=4)
        self.tm.register(hw_lbl, bg='card_bg', fg='text_secondary')
        hw_lbl.pack(fill='x', padx=10, pady=(0, 6))

        # 3 sub-tabs: [Tự động] [Khoanh vùng] [Nâng cao]
        trow = tk.Frame(self, bg=p['card_bg'])
        self.tm.register(trow, bg='card_bg')
        trow.pack(fill='x', padx=10, pady=(0, 6))
        for nm in ('Tự động', 'Khoanh vùng', 'Nâng cao'):
            b = tk.Button(trow, text=nm, command=lambda n=nm: self._switch_subtab(n),
                          bg=p['accent'] if nm == self._active_subtab else p['card_bg'],
                          fg=p['active_button_text'] if nm == self._active_subtab else p['text_secondary'],
                          bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10))
            b.pack(side='left', fill='x', expand=True)
            self._tab_btns[nm] = b

        # Scrollable content area
        cv = tk.Canvas(self, bg=p['main_panel_bg'], highlightthickness=0, bd=0)
        self.tm.register(cv, bg='main_panel_bg')
        sc = ttk.Scrollbar(self, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sc.set)
        sc.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        body = tk.Frame(cv, bg=p['main_panel_bg'])
        self.tm.register(body, bg='main_panel_bg')
        win_id = cv.create_window((0, 0), window=body, anchor='nw')
        body.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(win_id, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-e.delta / 120), 'units'))

        self.tab_host = tk.Frame(body, bg=p['main_panel_bg'])
        self.tm.register(self.tab_host, bg='main_panel_bg')
        self.tab_host.pack(fill='x', padx=10)

        self._build_tab_auto()
        self._build_tab_manual()
        self._build_tab_advanced()
        self._switch_subtab('Tự động')

        # Action buttons (§17)
        act = tk.Frame(body, bg=p['main_panel_bg'])
        self.tm.register(act, bg='main_panel_bg')
        act.pack(fill='x', padx=10, pady=(8, 4))
        b_scan = tk.Button(act, text='Quét vùng phụ đề', command=self.scan_current_frame,
                           bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.tm.register(b_scan, bg='card_bg', fg='text_primary')
        b_scan.pack(fill='x', pady=(0, 4))

        row2 = tk.Frame(act, bg=p['main_panel_bg'])
        self.tm.register(row2, bg='main_panel_bg')
        row2.pack(fill='x', pady=(0, 4))
        b_f1 = tk.Button(row2, text='Thử 1 frame', command=self.preview_one_frame,
                         bg=p['card_bg'], fg=p['accent'], bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10))
        b_s5 = tk.Button(row2, text='Thử 5 giây', command=lambda: self.start_video_removal(max_seconds=5.0),
                         bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.tm.register(b_f1, bg='card_bg', fg='accent')
        self.tm.register(b_s5, bg='card_bg', fg='text_primary')
        b_f1.pack(side='left', fill='x', expand=True, padx=(0, 4))
        b_s5.pack(side='left', fill='x', expand=True)

        self.btn_run = tk.Button(act, text='Bắt đầu xóa phụ đề (AI Offline)', command=lambda: self.start_video_removal(max_seconds=0.0),
                                 bg=p['accent'], fg=p['active_button_text'], bd=0, pady=7, cursor='hand2', font=('Segoe UI Semibold', -11))
        self.tm.register(self.btn_run, bg='accent', fg='active_button_text')
        self.btn_run.pack(fill='x', pady=(2, 4))

        # Pause / Cancel controls while running
        self.ctrl_row = tk.Frame(act, bg=p['main_panel_bg'])
        self.tm.register(self.ctrl_row, bg='main_panel_bg')
        self.btn_pause = tk.Button(self.ctrl_row, text='Tạm dừng', command=self._toggle_pause,
                                   bg=p['card_bg'], fg=p['text_primary'], bd=0, pady=4, cursor='hand2', font=('Segoe UI', -10))
        self.btn_cancel = tk.Button(self.ctrl_row, text='Hủy', command=self._cancel_job,
                                    bg=p['status_err'], fg='#FFFFFF', bd=0, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.btn_pause.pack(side='left', fill='x', expand=True, padx=(0, 4))
        self.btn_cancel.pack(side='left', fill='x', expand=True)

        # Progress & telemetry (§21)
        self.pb = ttk.Progressbar(act, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=(4, 2))
        self.lbl_prog = tk.Label(act, text='Sẵn sàng (100% Offline · Không cần API Key)', bg=p['main_panel_bg'],
                                 fg=p['text_secondary'], font=('Segoe UI', -9), anchor='w', wraplength=275, justify='left')
        self.tm.register(self.lbl_prog, bg='main_panel_bg', fg='text_secondary')
        self.lbl_prog.pack(fill='x', pady=(0, 6))

        # Non-destructive B1 Layer toggle (§22)
        b1_box = tk.Frame(act, bg=p['card_bg'], padx=8, pady=6)
        self.tm.register(b1_box, bg='card_bg')
        b1_box.pack(fill='x', pady=(2, 10))
        cb_b1 = tk.Checkbutton(b1_box, text='Bật lớp B1 – Video đã xóa Sub AI (không phá hủy gốc)',
                               variable=self.v_b1_on, command=self._toggle_b1_layer,
                               bg=p['card_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                               activebackground=p['card_bg'], font=('Segoe UI', -9), wraplength=245, justify='left')
        self.tm.register(cb_b1, bg='card_bg', fg='text_primary', selectcolor='input_bg')
        cb_b1.pack(anchor='w')

    def _combo_row(self, parent, lbl, var, vals):
        p = self.tm.colors
        r = tk.Frame(parent, bg=p['main_panel_bg'])
        self.tm.register(r, bg='main_panel_bg')
        r.pack(fill='x', pady=2)
        tk.Label(r, text=lbl, width=13, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        cb = ttk.Combobox(r, textvariable=var, values=vals, state='readonly')
        cb.pack(side='left', fill='x', expand=True)
        return cb

    def _slider_row(self, parent, lbl, var, lo, hi, unit='', step=1):
        p = self.tm.colors
        r = tk.Frame(parent, bg=p['main_panel_bg'])
        self.tm.register(r, bg='main_panel_bg')
        r.pack(fill='x', pady=2)
        tk.Label(r, text=lbl, width=11, anchor='w', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        vl = tk.Label(r, text=f'{var.get()}{unit}', width=5, anchor='e', bg=p['main_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10))
        vl.pack(side='right')
        sc = tk.Scale(r, from_=lo, to=hi, variable=var, orient='horizontal', showvalue=False, highlightthickness=0, bd=0,
                      bg=p['accent'], troughcolor=p['input_bg'], width=7, sliderlength=12,
                      command=lambda v, l=vl, u=unit: l.config(text=f'{int(float(v))}{u}'))
        self.tm.register(sc, bg='accent', troughcolor='input_bg')
        sc.pack(side='left', fill='x', expand=True, padx=4)

        def _wheel(ev):
            d = step if ev.delta > 0 else -step
            nv = max(lo, min(hi, int(var.get()) + d))
            var.set(nv)
            vl.config(text=f'{nv}{unit}')
            return 'break'

        sc.bind('<MouseWheel>', _wheel)
        return sc

    def _build_tab_auto(self):
        p = self.tm.colors
        f = tk.Frame(self.tab_host, bg=p['main_panel_bg'])
        self.tm.register(f, bg='main_panel_bg')
        self._tab_frames['Tự động'] = f

        self._combo_row(f, 'Phương thức:', self.v_method, ['Auto Smart', 'Khoanh vùng', 'Theo dõi nâng cao'])
        self._combo_row(f, 'Phát hiện chữ:', self.v_det, ['PP-OCRv4 Det (ONNX)', 'PP-OCRv6 Tiny', 'PP-OCRv5 Mobile'])
        self._combo_row(f, 'Model xóa:', self.v_inpaint, ['STTN Det', 'STTN Auto', 'LaMa', 'OpenCV (Telea)', 'OpenCV (NS)'])
        self._combo_row(f, 'Thiết bị:', self.v_device, ['Auto', 'GPU', 'CPU'])
        self._combo_row(f, 'Chế độ:', self.v_speed, ['Nhanh', 'Cân bằng', 'Chất lượng'])

        self._slider_row(f, 'Độ nhạy:', self.v_sens, 10, 100, '%', step=5)
        self._slider_row(f, 'Mở rộng:', self.v_expand, 0, 20, 'px', step=1)
        self._slider_row(f, 'Mềm mép:', self.v_feather, 0, 12, 'px', step=1)

        for txt, var in (
            ('Bám theo phụ đề (Smart Tracking)', self.v_track),
            ('Tự co giãn vùng xóa theo nét chữ', self.v_autoresize),
            ('Xóa viền chữ & dấu tiếng Việt', self.v_outline),
            ('Xóa bóng đổ dưới chữ', self.v_shadow),
            ('Bảo vệ khuôn mặt & chi tiết nền', self.v_face),
            ('Kiểm tra & sửa chữ còn sót', self.v_residual),
        ):
            cb = tk.Checkbutton(f, text=txt, variable=var, bg=p['main_panel_bg'], fg=p['text_primary'],
                                selectcolor=p['input_bg'], activebackground=p['main_panel_bg'], font=('Segoe UI', -10))
            self.tm.register(cb, bg='main_panel_bg', fg='text_primary', selectcolor='input_bg')
            cb.pack(anchor='w', pady=1)

    def _build_tab_manual(self):
        p = self.tm.colors
        f = tk.Frame(self.tab_host, bg=p['main_panel_bg'])
        self.tm.register(f, bg='main_panel_bg')
        self._tab_frames['Khoanh vùng'] = f
        tk.Label(f, text='Vùng tìm/xóa phụ đề thủ công (% khung hình):', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10)).pack(anchor='w', pady=(2, 4))
        self._slider_row(f, 'Trái (X0):', self.v_roi_x0, 0, 90, '%')
        self._slider_row(f, 'Phải (X1):', self.v_roi_x1, 10, 100, '%')
        self._slider_row(f, 'Trên (Y0):', self.v_roi_y0, 0, 95, '%')
        self._slider_row(f, 'Dưới (Y1):', self.v_roi_y1, 5, 100, '%')
        b = tk.Button(f, text='Áp dụng chế độ Khoanh vùng', command=lambda: (self.v_method.set('Khoanh vùng'), self.ui.status('Đã bật chế độ Khoanh vùng Xóa Sub AI')),
                      bg=p['card_bg'], fg=p['accent'], bd=0, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10))
        b.pack(fill='x', pady=(6, 2))

    def _build_tab_advanced(self):
        p = self.tm.colors
        f = tk.Frame(self.tab_host, bg=p['main_panel_bg'])
        self.tm.register(f, bg='main_panel_bg')
        self._tab_frames['Nâng cao'] = f
        tk.Label(f, text='Mở rộng mặt nạ độc lập 4 hướng (px):', bg=p['main_panel_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -10)).pack(anchor='w', pady=(2, 4))
        self._slider_row(f, 'Trái:', self.v_exp_l, 0, 20, 'px')
        self._slider_row(f, 'Phải:', self.v_exp_r, 0, 20, 'px')
        self._slider_row(f, 'Trên:', self.v_exp_t, 0, 20, 'px')
        self._slider_row(f, 'Dưới:', self.v_exp_b, 0, 20, 'px')
        cb = tk.Checkbutton(f, text='Mặt nạ bám sát nét chữ (Adaptive Stroke)', variable=self.v_stroke,
                            bg=p['main_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                            activebackground=p['main_panel_bg'], font=('Segoe UI', -10))
        cb.pack(anchor='w', pady=4)

    def _switch_subtab(self, name):
        self._active_subtab = name
        p = self.tm.colors
        for nm, fr in self._tab_frames.items():
            if nm == name:
                fr.pack(fill='x')
            else:
                fr.pack_forget()
        for nm, b in self._tab_btns.items():
            b.config(bg=p['accent'] if nm == name else p['card_bg'],
                     fg=p['active_button_text'] if nm == name else p['text_secondary'])

    def _build_config(self, max_seconds=0.0) -> SubRemoveConfig:
        rois = []
        if self.v_method.get() == 'Khoanh vùng':
            x0, x1 = sorted([self.v_roi_x0.get() / 100.0, self.v_roi_x1.get() / 100.0])
            y0, y1 = sorted([self.v_roi_y0.get() / 100.0, self.v_roi_y1.get() / 100.0])
            rois = [(x0, y0, max(x0 + 0.05, x1), max(y0 + 0.04, y1))]
        hints = [(c['a'], c['b']) for c in self.ui.m.get('clips', []) if c.get('k') in ('S1', 'S2')]
        return SubRemoveConfig(
            method=self.v_method.get(),
            det_model=self.v_det.get(),
            inpaint_model=self.v_inpaint.get(),
            device=self.v_device.get(),
            speed_mode=self.v_speed.get(),
            sensitivity=int(self.v_sens.get()),
            expand_px=int(self.v_expand.get()),
            expand_l=int(self.v_exp_l.get()),
            expand_r=int(self.v_exp_r.get()),
            expand_t=int(self.v_exp_t.get()),
            expand_b=int(self.v_exp_b.get()),
            feather_px=int(self.v_feather.get()),
            track_subtitle=bool(self.v_track.get()),
            auto_resize_box=bool(self.v_autoresize.get()),
            remove_outline=bool(self.v_outline.get()),
            remove_shadow=bool(self.v_shadow.get()),
            protect_faces=bool(self.v_face.get()),
            check_residual=bool(self.v_residual.get()),
            stroke_tight=bool(self.v_stroke.get()),
            manual_rois=rois,
            subtitle_hints=hints,
            max_seconds=float(max_seconds),
        )

    def _grab_current_frame_bgr(self):
        src = self.ui.m.get('file') or ''
        if not src or not Path(src).is_file():
            mb.showwarning(BM.APP_NAME, 'Hãy mở một video trên Timeline trước.', parent=self.ui.r)
            return None
        cap = cv2.VideoCapture(src)
        cap.set(cv2.CAP_PROP_POS_MSEC, float(max(0, self.ui.at)))
        ok, frame = cap.read()
        cap.release()
        if not ok or frame is None:
            mb.showerror(BM.APP_NAME, 'Không đọc được khung hình tại vị trí Playhead.', parent=self.ui.r)
            return None
        return frame

    def scan_current_frame(self):
        frame = self._grab_current_frame_bgr()
        if frame is None:
            return
        cfg = self._build_config()
        det = self.pipe._get_detector(cfg.sensitivity)
        boxes = self.pipe._detect_frame(frame, cfg, det)
        self._last_boxes = boxes
        self.lbl_prog.config(text=f'✓ Quét xong frame hiện tại: phát hiện {len(boxes)} vùng phụ đề.')
        self.ui.status(f'Xóa Sub AI: phát hiện {len(boxes)} vùng phụ đề tại {self.ui.at}ms')

    def preview_one_frame(self):
        frame = self._grab_current_frame_bgr()
        if frame is None:
            return
        cfg = self._build_config()
        self.lbl_prog.config(text=f'Đang thử 1 frame bằng {cfg.inpaint_model}…')

        def _work():
            # Prefer isolated CUDA worker if GPU selected & available
            sub_py = find_subremover_python(self.model_mgr.root)
            if sub_py and cfg.device != 'CPU' and not self.dev_mgr.torch_cuda:
                with tempfile.TemporaryDirectory() as td:
                    in_f = Path(td, 'in.png')
                    out_f = Path(td, 'out.png')
                    cfg_f = Path(td, 'cfg.json')
                    cv2.imwrite(str(in_f), frame)
                    cfg_f.write_text(json.dumps(asdict(cfg), ensure_ascii=False), encoding='utf-8')
                    p = subprocess.run(
                        [sub_py, '-m', 'modules.subtitle_remover.pipeline', '--mode', 'frame',
                         '--input', str(in_f), '--output', str(out_f), '--config-json', str(cfg_f),
                         '--app-root', str(self.model_mgr.root)],
                        cwd=str(self.model_mgr.root), capture_output=True, text=True, encoding='utf-8', errors='replace',
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=90,
                    )
                    if p.returncode == 0 and out_f.is_file():
                        clean = cv2.imread(str(out_f))
                        mask = cv2.imread(str(out_f) + '.mask.png', cv2.IMREAD_GRAYSCALE)
                        meta = {}
                        for ln in p.stdout.splitlines():
                            if ln.startswith('TUNVN_SR_DONE:'):
                                meta = json.loads(ln.split('TUNVN_SR_DONE:', 1)[1])
                        return {'clean_bgr': clean, 'mask_u8': mask, **meta}
            return self.pipe.process_single_frame(frame, cfg)

        def _done(res):
            self.lbl_prog.config(text=f"✓ Thử 1 frame xong ({res.get('elapsed_ms', 0)}ms · {res.get('device', 'cpu').upper()} · {len(res.get('boxes', []))} vùng)")
            self._open_compare_dialog(frame, res['clean_bgr'], res.get('mask_u8'))

        threading.Thread(target=lambda: self._run_bg(_work, _done), daemon=True).start()

    def _run_bg(self, fn, on_done):
        try:
            res = fn()
            self.ui.q.put(lambda r=res: on_done(r))
        except Exception as exc:
            self.ui.q.put(lambda e=str(exc): (self.lbl_prog.config(text=f'✖ Lỗi: {e[:110]}'), mb.showerror(BM.APP_NAME, e, parent=self.ui.r)))

    def _open_compare_dialog(self, orig_bgr, clean_bgr, mask_u8=None):
        """Interactive Before/After Split-Screen Comparison Dialog (§19)."""
        p = self.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title(f'{BM.APP_NAME} | So sánh Trước & Sau khi Xóa Sub AI')
        win.geometry('920x660')
        win.transient(self.ui.r)
        self.tm.track_window(win)

        orig_rgb = cv2.cvtColor(orig_bgr, cv2.COLOR_BGR2RGB)
        clean_rgb = cv2.cvtColor(clean_bgr, cv2.COLOR_BGR2RGB)
        H, W = orig_rgb.shape[:2]
        mode_v = tk.StringVar(value='So sánh')
        zoom_v = tk.StringVar(value='100%')
        split = [0.50]

        top = tk.Frame(win, bg=p['header_bg'], padx=10, pady=6)
        top.pack(fill='x')
        for m in ('Video gốc', 'Sau khi xóa', 'So sánh', 'Xem Mask'):
            tk.Radiobutton(top, text=m, variable=mode_v, value=m, indicatoron=False, command=lambda: _render(),
                           bg=p['card_bg'], selectcolor=p['accent'], fg=p['text_primary'], bd=0, padx=10, pady=4, cursor='hand2').pack(side='left', padx=3)
        cb_z = ttk.Combobox(top, textvariable=zoom_v, values=['50%', '100%', '150%', '200%', '400%'], state='readonly', width=7)
        cb_z.pack(side='right')
        cb_z.bind('<<ComboboxSelected>>', lambda _e: _render())
        tk.Label(top, text='Zoom:', bg=p['header_bg'], fg=p['text_secondary']).pack(side='right', padx=(0, 4))

        cv = tk.Canvas(win, bg='#0B0D14', highlightthickness=0, cursor='sb_h_double_arrow')
        cv.pack(fill='both', expand=True)
        photo_ref = [None]

        def _render(_e=None):
            cw, ch = max(200, cv.winfo_width()), max(200, cv.winfo_height())
            zf = int(zoom_v.get().rstrip('%')) / 100.0
            sc = min(cw / float(W), ch / float(H)) * zf
            dw, dh = max(2, int(W * sc)), max(2, int(H * sc))
            m = mode_v.get()
            if m == 'Video gốc':
                comp = orig_rgb
            elif m == 'Sau khi xóa':
                comp = clean_rgb
            elif m == 'Xem Mask' and mask_u8 is not None:
                comp = orig_rgb.copy()
                comp[mask_u8 > 0] = [255, 54, 95]
            else:
                comp = clean_rgb.copy()
                sx = max(1, min(W - 1, int(W * split[0])))
                comp[:, :sx] = orig_rgb[:, :sx]
            im = Image.fromarray(comp).resize((dw, dh), Image.BILINEAR)
            photo_ref[0] = ImageTk.PhotoImage(im)
            cv.delete('all')
            ox, oy = (cw - dw) // 2, (ch - dh) // 2
            cv.create_image(ox, oy, anchor='nw', image=photo_ref[0])
            if m == 'So sánh':
                lx = ox + int(dw * split[0])
                cv.create_line(lx, oy, lx, oy + dh, fill=p['accent'], width=2)
                cv.create_text(ox + 12, oy + 14, text='GỐC', anchor='nw', fill='#FFFFFF', font=('Segoe UI Semibold', -10))
                cv.create_text(ox + dw - 12, oy + 14, text='ĐÃ XÓA SUB AI', anchor='ne', fill=p['accent'], font=('Segoe UI Semibold', -10))

        def _drag(ev):
            if mode_v.get() != 'So sánh':
                return
            cw = max(1, cv.winfo_width())
            split[0] = max(0.05, min(0.95, ev.x / float(cw)))
            _render()

        cv.bind('<Configure>', _render)
        cv.bind('<Button-1>', _drag)
        cv.bind('<B1-Motion>', _drag)
        win.after(60, _render)

    def start_video_removal(self, max_seconds=0.0):
        if self.running:
            return
        src = self.ui.m.get('file') or ''
        if not src or not Path(src).is_file():
            mb.showwarning(BM.APP_NAME, 'Hãy mở video trên Timeline trước khi xóa phụ đề.', parent=self.ui.r)
            return
        cfg = self._build_config(max_seconds=max_seconds)
        seg_dir = self.model_mgr.root / 'cache' / 'processed_segments'
        seg_dir.mkdir(parents=True, exist_ok=True)
        tag = f'_test{int(max_seconds)}s' if max_seconds > 0 else '_clean'
        out_path = seg_dir / f'{Path(src).stem}{tag}_{int(time.time())}.mp4'

        self.running = True
        self.pb['value'] = 0
        self.btn_run.config(state='disabled')
        self.ctrl_row.pack(fill='x', pady=(0, 4), before=self.pb)

        def _prog_ui(stage, pct, extra):
            if not self.winfo_exists():
                return
            self.pb['value'] = pct
            fps_s = extra.get('fps', 0)
            eta_s = extra.get('eta_s', 0)
            dev_s = extra.get('device', '')
            self.lbl_prog.config(text=f"{stage} {pct:.1f}% • {fps_s} FPS • {dev_s} • Còn ~{eta_s:.0f}s")

        def _work():
            sub_py = find_subremover_python(self.model_mgr.root)
            if sub_py and cfg.device != 'CPU' and not self.dev_mgr.torch_cuda:
                with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as tf:
                    json.dump(asdict(cfg), tf, ensure_ascii=False)
                    cfg_f = tf.name
                try:
                    p = subprocess.Popen(
                        [sub_py, '-m', 'modules.subtitle_remover.pipeline', '--mode', 'video',
                         '--input', str(src), '--output', str(out_path), '--config-json', cfg_f,
                         '--app-root', str(self.model_mgr.root)],
                        cwd=str(self.model_mgr.root), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                        text=True, encoding='utf-8', errors='replace',
                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    )
                    self._proc = p
                    final_res = None
                    for ln in p.stdout:
                        ln = ln.strip()
                        if ln.startswith('TUNVN_SR_PROG:'):
                            d = json.loads(ln.split('TUNVN_SR_PROG:', 1)[1])
                            self.ui.q.put(lambda dd=d: _prog_ui(dd['stage'], dd['pct'], dd.get('extra', {})))
                        elif ln.startswith('TUNVN_SR_DONE:'):
                            final_res = json.loads(ln.split('TUNVN_SR_DONE:', 1)[1])
                    rc = p.wait()
                    self._proc = None
                    if rc == 0 and final_res and final_res.get('ok'):
                        return final_res
                    err = p.stderr.read()[-300:] if p.stderr else ''
                    raise RuntimeError(err or f'Worker GPU thoát mã {rc}')
                finally:
                    try:
                        os.unlink(cfg_f)
                    except OSError:
                        pass
            return self.pipe.process_video(
                src, str(out_path), cfg,
                on_progress=lambda st, stg, pc, ex: self.ui.q.put(lambda s=stg, p0=pc, e=ex: _prog_ui(s, p0, e)),
            )

        def _done(res):
            self.running = False
            self.btn_run.config(state='normal')
            self.ctrl_row.pack_forget()
            if not res or not res.get('ok'):
                self.lbl_prog.config(text=res.get('error', 'Đã hủy.') if isinstance(res, dict) else 'Đã hủy.')
                return
            self.pb['value'] = 100
            self.lbl_prog.config(
                text=f"✓ Hoàn tất! {res['frames']} frame ({res['fps']} FPS · {res['device'].upper()}) • {res['size_mb']} MB"
            )
            # Attach non-destructive B1 layer to project (§22)
            if max_seconds <= 0:
                self.ui.m['sub_remover_orig_file'] = self.ui.m.get('sub_remover_orig_file') or src
                self.ui.m['sub_remover_clean_file'] = res['output_path']
                self.ui.m['sub_remover_enabled'] = True
                self.v_b1_on.set(True)
                self._apply_b1_source(True)
                self.ui.status(f"Đã bật lớp B1 Xóa Sub AI ({res['model']} · {res['fps']} FPS)")
            else:
                mb.showinfo(BM.APP_NAME, f"✓ Đã xuất đoạn thử 5 giây sạch phụ đề:\n{res['output_path']}\n({res['fps']} FPS · {res['device'].upper()})", parent=self.ui.r)

        def _err(msg):
            self.running = False
            self.btn_run.config(state='normal')
            self.ctrl_row.pack_forget()
            self.lbl_prog.config(text=f'✖ Lỗi: {msg[:110]}')
            mb.showerror(BM.APP_NAME, msg, parent=self.ui.r)

        def _runner():
            try:
                r = _work()
                self.ui.q.put(lambda res=r: _done(res))
            except Exception as exc:
                self.ui.q.put(lambda m=str(exc): _err(m))

        threading.Thread(target=_runner, daemon=True, name='tunvn_subremover_ui').start()

    def _toggle_pause(self):
        if self.pipe.pause_ev.is_set():
            self.pipe.pause_ev.clear()
            self.btn_pause.config(text='Tạm dừng')
        else:
            self.pipe.pause_ev.set()
            self.btn_pause.config(text='Tiếp tục')

    def _cancel_job(self):
        self.pipe.cancel_ev.set()
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def _toggle_b1_layer(self):
        en = bool(self.v_b1_on.get())
        self.ui.m['sub_remover_enabled'] = en
        self._apply_b1_source(en)

    def _apply_b1_source(self, use_clean: bool):
        clean_f = self.ui.m.get('sub_remover_clean_file') or ''
        orig_f = self.ui.m.get('sub_remover_orig_file') or self.ui.m.get('file') or ''
        target = clean_f if (use_clean and clean_f and Path(clean_f).is_file()) else orig_f
        if target and target != self.ui.m.get('file'):
            self.ui.m['file'] = target
            for c in self.ui.m.get('clips', []):
                if c.get('k') == 'V1':
                    c['file'] = target
            self.ui.refresh(False)
            self.ui.draw()

    def open_model_manager(self):
        """Full Offline Model Manager Dialog (§08, §09)."""
        p = self.tm.colors
        win = tk.Toplevel(self.ui.r, bg=p['modal_bg'])
        win.title(f'{BM.APP_NAME} | QUẢN LÝ MODEL XÓA SUB (OFFLINE)')
        win.geometry('780x500')
        win.transient(self.ui.r)
        self.tm.track_window(win)

        tk.Label(win, text='QUẢN LÝ MODEL XÓA SUB (100% OFFLINE — KHÔNG API KEY)', bg=p['modal_bg'],
                 fg=p['text_primary'], font=('Segoe UI Semibold', -13)).pack(anchor='w', padx=14, pady=(12, 4))
        tk.Label(win, text=self.dev_mgr.summary_text(), bg=p['modal_bg'], fg=p['accent'],
                 font=('Segoe UI', -10)).pack(anchor='w', padx=14, pady=(0, 8))

        cols = ('name', 'ver', 'size', 'dev', 'status', 'lic')
        tv = ttk.Treeview(win, columns=cols, show='headings', height=9)
        for cid, txt, w in (
            ('name', 'Model', 220), ('ver', 'Phiên bản', 85), ('size', 'Dung lượng', 80),
            ('dev', 'Thiết bị', 100), ('status', 'Trạng thái', 90), ('lic', 'Giấy phép', 170),
        ):
            tv.heading(cid, text=txt)
            tv.column(cid, width=w, anchor='w')
        tv.pack(fill='both', expand=True, padx=14, pady=(0, 8))

        lbl_st = tk.Label(win, text='Sẵn sàng.', bg=p['modal_bg'], fg=p['text_secondary'], anchor='w', font=('Segoe UI', -10))
        lbl_st.pack(fill='x', padx=14, pady=(0, 6))

        def _reload():
            tv.delete(*tv.get_children())
            for it in self.model_mgr.list_status():
                tv.insert('', 'end', iid=it['id'], values=(
                    it['name'], it['version'], f"{it['actual_mb']:.1f} MB", it['device'], it['status'], it['license'],
                ))

        def _dl_sel():
            sel = tv.selection()
            if not sel:
                return
            mid = sel[0]
            lbl_st.config(text=f'Đang tải {mid}…')
            def _w():
                ok, msg = self.model_mgr.download_model(
                    mid,
                    on_progress=lambda g, t, sp, eta: win.after(0, lambda: lbl_st.config(
                        text=f'Đang tải {mid}: {g/1048576:.1f}/{t/1048576:.1f} MB ({sp/1048576:.1f} MB/s)'
                    )),
                )
                win.after(0, lambda: (lbl_st.config(text=msg), _reload()))
            threading.Thread(target=_w, daemon=True).start()

        def _remove_sel():
            sel = tv.selection()
            if sel and mb.askyesno(BM.APP_NAME, f'Gỡ bỏ model {sel[0]}?', parent=win):
                self.model_mgr.remove_model(sel[0])
                _reload()
                lbl_st.config(text=f'Đã gỡ model {sel[0]}.')

        def _export_pack():
            dest = fd.asksaveasfilename(title='Xuất gói tài nguyên Offline', defaultextension='.zip',
                                        initialfile='TunVN_SubRemover_Offline.zip', filetypes=[('ZIP', '*.zip')], parent=win)
            if not dest:
                return
            lbl_st.config(text='Đang đóng gói TunVN_SubRemover_Offline.zip…')
            def _w():
                zp, n = self.model_mgr.export_offline_pack(Path(dest))
                win.after(0, lambda: lbl_st.config(text=f'✓ Đã xuất {n} tệp vào {zp.name} ({zp.stat().st_size/1048576:.1f} MB)'))
            threading.Thread(target=_w, daemon=True).start()

        def _import_pack():
            src = fd.askopenfilename(title='Nhập gói tài nguyên Offline', filetypes=[('ZIP', '*.zip')], parent=win)
            if not src:
                return
            ok, msg = self.model_mgr.import_offline_pack(Path(src))
            _reload()
            lbl_st.config(text=msg)

        bar = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=8)
        bar.pack(fill='x')
        for txt, fn in (
            ('Tải', _dl_sel),
            ('Kiểm tra', lambda: (self.model_mgr.write_manifest(), _reload(), lbl_st.config(text='✓ Đã xác minh toàn bộ model & cập nhật manifest.'))),
            ('Gỡ', _remove_sel),
            ('Mở thư mục', lambda: os.startfile(str(self.model_mgr.models_dir)) if os.name == 'nt' else None),
            ('Nhập gói Offline', _import_pack),
            ('Xuất gói Offline', _export_pack),
        ):
            tk.Button(bar, text=txt, command=fn, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=9, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
        tk.Button(bar, text='Đóng', command=win.destroy, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')
        _reload()
