"""High-performance Video Playback Engine for DM Tool Editor:
- Hardware Decoder detection & automatic safe fallback (NVDEC/CUDA, D3D11VA, QSV, AMF, DXVA2, CPU)
- Smart Bounded Frame Buffer (0.3-1.0s lookahead) with dedicated Decode Worker & PTS Clock
- Fast-path instant audio playback + cached multi-track audio mix
- Preview Quality Scaling (Auto / Full / 1/2 / 1/4 / 1/8) without altering Export quality
- Background Proxy Video generator (360p / 540p / 720p / 1080p) with cancel & cache management
- Real-time Performance Diagnostics HUD & Theme-synced Performance Settings dialog."""
import ctypes
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from pathlib import Path
import tkinter as tk
from tkinter import messagebox as mb, ttk

import studio_core as C
import themes

PERF_CFG_PATH = Path.home() / '.dm_editor' / 'perf.json'
CACHE_ROOT = Path.home() / '.dm_editor' / 'cache'
PROXY_ROOT = Path.home() / '.dm_editor' / 'proxy'

PERF_MODES = ('Tự động', 'Ưu tiên mượt', 'Cân bằng', 'Chất lượng cao')
PREVIEW_QUALITIES = ('Auto', 'Full', '1/2', '1/4', '1/8')
QUALITY_SCALES = {'Auto': 1.0, 'Full': 1.0, '1/2': 0.5, '1/4': 0.25, '1/8': 0.125}
PROXY_RESOLUTIONS = ('360p', '540p', '720p', '1080p')
PROXY_HEIGHTS = {'360p': 360, '540p': 540, '720p': 720, '1080p': 1080}

DEFAULT_PERF_CFG = {
    'mode': 'Tự động',
    'decoder': 'Tự động',
    'preview_quality': 'Auto',
    'quality_priority': True,
    'proxy_res': '720p',
    'gpu_accel': True,
    'hw_decode': True,
    'smart_buffer': True,
    'auto_preview': True,
    'cache_thumb': True,
    'cache_wave': True,
    'throttle_bg': True,
    'show_hud': False,
    'show_player_hud': False,
    'auto_proxy': False,
    'cache_limit_mb': 512,
}


def load_perf_cfg(path=PERF_CFG_PATH):
    cfg = dict(DEFAULT_PERF_CFG)
    try:
        raw = json.loads(Path(path).read_text(encoding='utf8'))
        if isinstance(raw, dict):
            for k in cfg:
                if k in raw:
                    cfg[k] = raw[k]
            # Default OFF for Player Performance Overlay unless user explicitly opted into show_player_hud
            if 'show_player_hud' not in raw:
                cfg['show_player_hud'] = False
                cfg['show_hud'] = False
            else:
                cfg['show_hud'] = bool(cfg['show_player_hud'])
    except Exception:
        pass
    return cfg


def save_perf_cfg(cfg, path=PERF_CFG_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    safe = {k: cfg.get(k, v) for k, v in DEFAULT_PERF_CFG.items()}
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(path)


def dir_size_mb(folder):
    p = Path(folder)
    if not p.is_dir():
        return 0.0
    total = 0
    for f in p.rglob('*'):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return total / (1024 * 1024)


def clear_dir_contents(folder):
    p = Path(folder)
    if not p.is_dir():
        return 0
    removed = 0
    for f in list(p.iterdir()):
        try:
            if f.is_file():
                f.unlink()
                removed += 1
            elif f.is_dir():
                shutil.rmtree(f, ignore_errors=True)
                removed += 1
        except OSError:
            pass
    return removed


def get_system_ram_info():
    """Read real OS RAM usage via Win32 GlobalMemoryStatusEx (zero external deps)."""
    if sys.platform != 'win32':
        return None
    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ('dwLength', ctypes.c_ulong),
            ('dwMemoryLoad', ctypes.c_ulong),
            ('ullTotalPhys', ctypes.c_ulonglong),
            ('ullAvailPhys', ctypes.c_ulonglong),
            ('ullTotalPageFile', ctypes.c_ulonglong),
            ('ullAvailPageFile', ctypes.c_ulonglong),
            ('ullTotalVirtual', ctypes.c_ulonglong),
            ('ullAvailVirtual', ctypes.c_ulonglong),
            ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
        ]
    try:
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            used_gb = (st.ullTotalPhys - st.ullAvailPhys) / (1024 ** 3)
            tot_gb = st.ullTotalPhys / (1024 ** 3)
            return used_gb, tot_gb, int(st.dwMemoryLoad)
    except Exception:
        pass
    return None


class HardwareAccelerator:
    """Detects real FFmpeg hardware decoders & GPU info once at startup."""

    def __init__(self):
        self.hwaccels = set()
        self.gpu_name = 'N/A'
        self.vram_total_mb = 0
        self.vram_used_mb = 0
        self.gpu_util_pct = None
        self.has_nvidia = False
        self.failed_hw = set()
        self.last_error = ''
        self._probed = False

    def probe(self):
        if self._probed:
            return
        self._probed = True
        if shutil.which('ffmpeg'):
            try:
                out = subprocess.run(
                    ['ffmpeg', '-hide_banner', '-hwaccels'],
                    capture_output=True, text=True, encoding='utf-8', errors='replace',
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=5,
                )
                for ln in (out.stdout or '').splitlines():
                    tok = ln.strip().lower()
                    if tok and 'hardware' not in tok and ' ' not in tok:
                        self.hwaccels.add(tok)
            except Exception:
                pass
        self.poll_gpu_metrics()

    def poll_gpu_metrics(self):
        if not shutil.which('nvidia-smi'):
            return
        try:
            out = subprocess.run(
                ['nvidia-smi', '--query-gpu=name,memory.used,memory.total,utilization.gpu', '--format=csv,noheader,nounits'],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=3,
            )
            line = (out.stdout or '').strip().splitlines()
            if line:
                parts = [x.strip() for x in line[0].split(',')]
                if len(parts) >= 4:
                    self.gpu_name = parts[0]
                    self.vram_used_mb = int(float(parts[1]))
                    self.vram_total_mb = int(float(parts[2]))
                    self.gpu_util_pct = int(float(parts[3]))
                    self.has_nvidia = True
        except Exception:
            pass

    def available_options(self):
        self.probe()
        opts = ['Tự động']
        if self.has_nvidia and 'cuda' in self.hwaccels:
            opts.append('NVIDIA')
        if 'qsv' in self.hwaccels:
            opts.append('Intel')
        if 'amf' in self.hwaccels:
            opts.append('AMD')
        if 'd3d11va' in self.hwaccels:
            opts.append('Direct3D 11')
        if 'dxva2' in self.hwaccels:
            opts.append('DXVA2')
        opts.append('CPU')
        return opts

    def select_hwaccel_args(self, cfg, width=0, height=0, vcodec=''):
        """Return (ffmpeg_input_prefix_args, label_str) based on real hardware + codec + user config."""
        self.probe()
        if not cfg.get('gpu_accel', True) or not cfg.get('hw_decode', True):
            return [], 'CPU (Software)'
        choice = cfg.get('decoder', 'Tự động')
        mapping = {
            'NVIDIA': ('cuda', 'NVIDIA NVDEC (cuda)'),
            'Intel': ('qsv', 'Intel QSV'),
            'AMD': ('amf', 'AMD AMF'),
            'Direct3D 11': ('d3d11va', 'Direct3D 11 VA'),
            'DXVA2': ('dxva2', 'DXVA2'),
            'CPU': (None, 'CPU (Software)'),
        }
        if choice in mapping:
            hw, label = mapping[choice]
            if hw and hw in self.hwaccels and hw not in self.failed_hw:
                return ['-hwaccel', hw], label
            return [], 'CPU (Software)'

        # Smart Auto: use GPU hardware decode for high-res (>= 1440p) or heavy codecs (HEVC/AV1/VP9)
        heavy = (max(width, height) >= 1920) or (str(vcodec).lower() in ('hevc', 'h265', 'av1', 'vp9'))
        if heavy:
            for hw, label in (
                ('cuda', 'NVIDIA NVDEC (cuda)'),
                ('d3d11va', 'Direct3D 11 VA'),
                ('qsv', 'Intel QSV'),
                ('amf', 'AMD AMF'),
                ('dxva2', 'DXVA2'),
            ):
                if hw == 'cuda' and not self.has_nvidia:
                    continue
                if hw in self.hwaccels and hw not in self.failed_hw:
                    return ['-hwaccel', hw], label
        return [], 'CPU (Software)'

    def mark_failed(self, hw_name, err=''):
        if hw_name:
            self.failed_hw.add(hw_name)
        self.last_error = str(err)[:160]


class ProxyManager:
    """Background Proxy Video generator with cancel, timestamp sync, and cache reuse."""

    def __init__(self, ui):
        self.ui = ui
        self.proxies = {}     # source_norm_path -> proxy_mp4_path
        self.active_proc = None
        self.cancel_ev = threading.Event()
        self.status_text = 'Tắt'

    def _norm(self, path):
        return os.path.normcase(os.path.normpath(str(Path(path).resolve())))

    def proxy_path_for(self, src_path, res_label='720p'):
        PROXY_ROOT.mkdir(parents=True, exist_ok=True)
        p = Path(src_path)
        sig = f'{self._norm(p)}|{p.stat().st_mtime if p.is_file() else 0}|{res_label}'
        return PROXY_ROOT / f'{hashlib.md5(sig.encode("utf8")).hexdigest()}_{res_label}.mp4'

    def get_proxy(self, src_path, res_label='720p'):
        if not src_path:
            return None
        key = self._norm(src_path)
        if key in self.proxies and Path(self.proxies[key]).is_file():
            return self.proxies[key]
        candidate = self.proxy_path_for(src_path, res_label)
        if candidate.is_file() and candidate.stat().st_size > 1024:
            self.proxies[key] = str(candidate)
            return str(candidate)
        return None

    def cancel(self):
        self.cancel_ev.set()
        if self.active_proc and self.active_proc.poll() is None:
            try:
                self.active_proc.terminate()
            except Exception:
                pass
        self.status_text = 'Đã hủy'

    def build_proxy(self, src_path, res_label='720p', on_done=None):
        existing = self.get_proxy(src_path, res_label)
        if existing:
            self.status_text = f'Đang dùng ({res_label})'
            if on_done:
                on_done(existing)
            return
        dest = self.proxy_path_for(src_path, res_label)
        tmp_dest = dest.with_suffix('.part.mp4')
        h = PROXY_HEIGHTS.get(res_label, 720)
        self.cancel_ev.clear()
        self.status_text = f'Đang tạo ({res_label})…'

        def work():
            cmd = [
                'ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(src_path),
                '-vf', f"scale='if(gte(iw,ih),-2,min({h},iw))':'if(gte(iw,ih),min({h},ih),-2)'",
                '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '26',
                '-g', '15', '-bf', '0', '-pix_fmt', 'yuv420p',
                '-c:a', 'aac', '-b:a', '128k', '-fps_mode', 'passthrough',
                str(tmp_dest),
            ]
            p = subprocess.Popen(cmd, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.active_proc = p
            rc = p.wait()
            self.active_proc = None
            if self.cancel_ev.is_set() or rc != 0 or not tmp_dest.is_file():
                try:
                    tmp_dest.unlink(missing_ok=True)
                except OSError:
                    pass
                return None
            tmp_dest.replace(dest)
            self.proxies[self._norm(src_path)] = str(dest)
            return str(dest)

        def done(path):
            if path:
                self.status_text = f'Sẵn sàng ({res_label})'
                self.ui.status(f'Proxy {res_label} đã sẵn sàng')
                if on_done:
                    on_done(path)
            else:
                self.status_text = 'Tắt'

        self.ui.job(work, done, lambda e: setattr(self, 'status_text', 'Lỗi Proxy'))


class PerfStats:
    """Tracks real live playback metrics for the Diagnostics HUD."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.src_fps = 0.0
        self.frame_times = deque(maxlen=40)
        self.decode_ms = deque(maxlen=30)
        self.render_ms = deque(maxlen=30)
        self.total_frames = 0
        self.dropped_frames = 0
        self.decoder_label = 'CPU (Software)'
        self.buffer_len = 0
        self.buffer_cap = 24
        self.av_drift_ms = 0.0
        self.active_quality = 'Auto'
        self.last_play_response_ms = 0.0
        self.last_seek_response_ms = 0.0

    def record_frame(self, dec_ms, ren_ms, drift_ms=0.0):
        now = time.perf_counter()
        self.frame_times.append(now)
        self.decode_ms.append(dec_ms)
        self.render_ms.append(ren_ms)
        self.av_drift_ms = drift_ms
        self.total_frames += 1

    def record_drop(self, n=1):
        self.dropped_frames += n
        self.total_frames += n

    @property
    def real_fps(self):
        if len(self.frame_times) < 2:
            return 0.0
        span = self.frame_times[-1] - self.frame_times[0]
        return (len(self.frame_times) - 1) / span if span > 0 else 0.0

    @property
    def drop_pct(self):
        return (100.0 * self.dropped_frames / self.total_frames) if self.total_frames else 0.0

    @property
    def avg_decode_ms(self):
        return sum(self.decode_ms) / len(self.decode_ms) if self.decode_ms else 0.0

    @property
    def avg_render_ms(self):
        return sum(self.render_ms) / len(self.render_ms) if self.render_ms else 0.0


def can_fast_direct_audio(m):
    """Return True if audio is unmodified original video audio (skip slow mix.wav build!)."""
    hidden = set(m.get('hidden', []))
    if 'V1' in hidden or 'V1_AUDIO' in hidden or not m.get('audio'):
        return False
    active_a = [c for c in m.get('clips', []) if c['k'].startswith('A') and c['k'] not in hidden and not c.get('muted') and c.get('vol', 100)]
    v1 = [x for x in m.get('clips', []) if x['k'] == 'V1']
    if len(v1) != 1:
        return False
    vc = v1[0]
    if (
        vc.get('muted') or vc.get('audio_detached') or vc.get('freeze')
        or vc.get('a', 0) != 0 or vc.get('offset', 0) != 0
        or int(vc.get('audio_offset', 0)) != 0
        or abs(float(vc.get('speed', 1.0)) - 1.0) >= 0.01
        or int(vc.get('vol', 100)) != 100
        or vc.get('fadein') or vc.get('fadeout')
    ):
        return False
    if not active_a:
        return True
    if len(active_a) == 1:
        c = active_a[0]
        return (
            c['k'] == 'A2'
            and c.get('file') == m.get('file')
            and c.get('a', 0) == 0
            and c.get('offset', 0) == 0
            and abs(float(c.get('speed', 1.0)) - 1.0) < 0.01
            and int(c.get('vol', 100)) == 100
            and not c.get('fadein')
            and not c.get('fadeout')
        )
    return False


def compute_display_rect(viewport_w, viewport_h, canvas_w, canvas_h,
                         view_mode='fit', view_zoom=1.0, pan_x=0.0, pan_y=0.0):
    """Compute exact display rectangle (display_w, display_h, offset_x, offset_y, scale)
    inside the Player viewport, strictly separated from Preview decode resolution.

    - Fit-to-View ('fit'): scale = min(viewport_w / canvas_w, viewport_h / canvas_h),
      NEVER capped at 1.0 so the video always fills maximum available height/width.
    - '100%': 1:1 logical canvas pixels (independent of Preview Quality).
    - 'custom': fit_scale * clamp(view_zoom, 0.25, 3.0) with pan offsets.
    """
    vw = max(16, int(viewport_w))
    vh = max(16, int(viewport_h))
    cw = max(2, int(canvas_w))
    ch = max(2, int(canvas_h))

    fit_scale = min(vw / cw, vh / ch)
    if view_mode == '100%':
        scale = 1.0
    elif view_mode == 'custom':
        z = max(0.25, min(3.0, float(view_zoom or 1.0)))
        scale = fit_scale * z
    else:
        scale = fit_scale

    disp_w = max(2, int(round(cw * scale)))
    disp_h = max(2, int(round(ch * scale)))
    px = float(pan_x) if view_mode in ('100%', 'custom') else 0.0
    py = float(pan_y) if view_mode in ('100%', 'custom') else 0.0
    off_x = (vw - disp_w) / 2.0 + px
    off_y = (vh - disp_h) / 2.0 + py
    return {
        'viewport_w': vw,
        'viewport_h': vh,
        'canvas_w': cw,
        'canvas_h': ch,
        'display_w': disp_w,
        'display_h': disp_h,
        'offset_x': off_x,
        'offset_y': off_y,
        'scale': scale,
        'fit_scale': fit_scale,
    }


def compute_decode_size(display_w, display_h, canvas_w, canvas_h,
                        quality_mode='Auto', perf_mode='Tự động', playing=False,
                        quality_priority=True):
    """Compute FFmpeg decode resolution (dec_w, dec_h) strictly for detail/performance.
    - Full: ALWAYS full crisp resolution (1.0x), never downscaled.
    - Auto: Full crisp resolution when paused or quality_priority=True; adaptive when playing in perf mode.
    - 1/2 / 1/4: Reduces decode load while display size remains 100% unchanged."""
    dw = max(16, int(display_w))
    dh = max(16, int(display_h))
    cw = max(16, int(canvas_w))
    ch = max(16, int(canvas_h))

    base_scale = min(1.0, min(cw / dw, ch / dh)) if (dw > cw or dh > ch) else 1.0
    bw = max(16, int(round(dw * base_scale)))
    bh = max(16, int(round(dh * base_scale)))

    if quality_mode == 'Full':
        q_scale = 1.0
    elif quality_mode in ('1/2', '1/4', '1/8'):
        q_scale = QUALITY_SCALES[quality_mode]
    else:
        # Auto: prioritize crisp Full resolution whenever paused or quality_priority is active
        if not playing or quality_priority or perf_mode == 'Chất lượng cao':
            q_scale = 1.0
        elif perf_mode == 'Ưu tiên mượt':
            q_scale = 0.5
        elif perf_mode == 'Cân bằng':
            q_scale = 0.75
        else:
            q_scale = 1.0

    dec_w = max(64, int(round(bw * q_scale / 2.0)) * 2)
    dec_h = max(64, int(round(bh * q_scale / 2.0)) * 2)
    return dec_w, dec_h


def effective_preview_size(view_size, quality_mode, perf_mode, playing):
    """Backward-compatible wrapper returning decode target size."""
    vw, vh = max(16, int(view_size[0])), max(16, int(view_size[1]))
    return compute_decode_size(vw, vh, vw * 4, vh * 4, quality_mode, perf_mode, playing)


def open_performance_dialog(ui):
    """Theme-synced Settings > Performance dialog (§03, §07, §12, §13)."""
    existing = getattr(ui, 'perf_win', None)
    if existing and existing.winfo_exists():
        existing.lift()
        return

    p = ui.tm.colors
    cfg = dict(ui.perf_cfg)
    w = tk.Toplevel(ui.r, bg=p['modal_bg'])
    w.title('Cài đặt Hiệu suất & Giải mã Video — TunVN')
    w.resizable(False, False)
    w.transient(ui.r)
    ui.perf_win = w
    ui.tm.register(w, bg='modal_bg')
    ui.tm.track_window(w)

    f = tk.Frame(w, bg=p['modal_bg'], padx=16, pady=14)
    ui.tm.register(f, bg='modal_bg')
    f.pack(fill='both', expand=True)

    tk.Label(f, text='Cài đặt Hiệu suất phát Video', bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -14)).pack(anchor='w', pady=(0, 8))

    hw = ui.hw_accel
    hw.probe()
    gpu_info = f'{hw.gpu_name} ({hw.vram_total_mb} MiB VRAM)' if hw.has_nvidia else 'Không phát hiện NVIDIA GPU (dùng DXVA/CPU)'
    tk.Label(f, text='Phần cứng: ' + gpu_info, bg=p['modal_bg'], fg=p['accent'],
             font=('Segoe UI', -10, 'bold')).pack(anchor='w', pady=(0, 8))

    v_mode = tk.StringVar(value=cfg['mode'])
    v_dec = tk.StringVar(value=cfg['decoder'])
    v_qual = tk.StringVar(value=cfg['preview_quality'])
    v_pres = tk.StringVar(value=cfg['proxy_res'])
    v_lim = tk.IntVar(value=int(cfg['cache_limit_mb']))

    def combo_row(lbl_txt, var, vals):
        r = tk.Frame(f, bg=p['modal_bg'])
        r.pack(fill='x', pady=3)
        tk.Label(r, text=lbl_txt, width=20, anchor='w', bg=p['modal_bg'], fg=p['text_secondary'],
                 font=('Segoe UI', -11)).pack(side='left')
        cb = ttk.Combobox(r, textvariable=var, values=vals, state='readonly', width=22)
        cb.pack(side='left', fill='x', expand=True)
        return cb

    combo_row('Chế độ hoạt động:', v_mode, list(PERF_MODES))
    combo_row('Bộ giải mã video:', v_dec, hw.available_options())
    combo_row('Chất lượng Preview:', v_qual, list(PREVIEW_QUALITIES))
    combo_row('Độ phân giải Proxy:', v_pres, list(PROXY_RESOLUTIONS))

    tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=8)

    bool_vars = {}
    checks = [
        ('gpu_accel', 'Tăng tốc GPU'),
        ('hw_decode', 'Giải mã phần cứng khi tương thích'),
        ('smart_buffer', 'Bộ đệm hình ảnh thông minh (Smart Frame Buffer)'),
        ('auto_preview', 'Tự động tối ưu Preview khi quá tải'),
        ('cache_thumb', 'Cache thumbnail'),
        ('cache_wave', 'Cache waveform'),
        ('throttle_bg', 'Tạm giảm tác vụ nền khi phát'),
        ('show_player_hud', 'Hiển thị thông số hiệu suất Player'),
        ('auto_proxy', 'Tự động đề xuất / tạo Proxy cho video 4K / HEVC'),
    ]
    for k, lbl_txt in checks:
        bv = tk.BooleanVar(value=bool(cfg.get(k, False)))
        bool_vars[k] = bv
        tk.Checkbutton(
            f, text=lbl_txt, variable=bv,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['accent'],
            font=('Segoe UI', -11),
        ).pack(anchor='w', pady=1)

    tk.Frame(f, bg=p['divider'], height=1).pack(fill='x', pady=8)

    # Cache & Proxy section
    c_lbl = tk.Label(
        f,
        text=f'Cache: {dir_size_mb(CACHE_ROOT):.1f} MB   •   Proxy: {dir_size_mb(PROXY_ROOT):.1f} MB   •   Giới hạn: {v_lim.get()} MB',
        bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10),
    )
    c_lbl.pack(anchor='w', pady=(0, 6))

    c_row = tk.Frame(f, bg=p['modal_bg'])
    c_row.pack(fill='x', pady=(0, 8))

    def do_clear_cache():
        clear_dir_contents(CACHE_ROOT)
        c_lbl.config(text=f'Cache: {dir_size_mb(CACHE_ROOT):.1f} MB   •   Proxy: {dir_size_mb(PROXY_ROOT):.1f} MB')
        ui.status('Đã xóa bộ nhớ Cache')

    def do_clear_proxy():
        ui.proxy_mgr.cancel()
        ui.proxy_mgr.proxies.clear()
        clear_dir_contents(PROXY_ROOT)
        c_lbl.config(text=f'Cache: {dir_size_mb(CACHE_ROOT):.1f} MB   •   Proxy: {dir_size_mb(PROXY_ROOT):.1f} MB')
        ui.status('Đã xóa bộ nhớ Proxy')

    def do_build_proxy():
        if not ui.m.get('file'):
            return ui.status('Mở video trước khi tạo Proxy')
        ui.proxy_mgr.build_proxy(ui.m['file'], v_pres.get())

    for txt, fn in (
        ('Xóa Cache', do_clear_cache),
        ('Xóa Proxy', do_clear_proxy),
        ('Tạo Proxy ngay', do_build_proxy),
        ('Giám sát & Chẩn đoán', lambda: (__import__('performance_engine').open_performance_monitor(ui))),
    ):
        tk.Button(c_row, text=txt, command=fn, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, relief='flat', padx=8, pady=4, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 5))

    foot = tk.Frame(f, bg=p['modal_bg'])
    foot.pack(fill='x', pady=(6, 0))

    def do_reset():
        v_mode.set(DEFAULT_PERF_CFG['mode'])
        v_dec.set(DEFAULT_PERF_CFG['decoder'])
        v_qual.set(DEFAULT_PERF_CFG['preview_quality'])
        v_pres.set(DEFAULT_PERF_CFG['proxy_res'])
        for k, bv in bool_vars.items():
            bv.set(DEFAULT_PERF_CFG[k])

    def do_apply():
        new_cfg = {
            'mode': v_mode.get(),
            'decoder': v_dec.get(),
            'preview_quality': v_qual.get(),
            'proxy_res': v_pres.get(),
            'cache_limit_mb': v_lim.get(),
        }
        for k, bv in bool_vars.items():
            new_cfg[k] = bool(bv.get())
        ui.apply_perf_cfg(new_cfg)
        w.destroy()
        ui.perf_win = None

    tk.Button(foot, text='Khôi phục mặc định', command=do_reset, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, relief='flat', padx=10, pady=5, cursor='hand2').pack(side='left')
    tk.Button(foot, text='Áp dụng', command=do_apply, bg=p['accent'], fg=p['active_button_text'],
              bd=0, relief='flat', padx=14, pady=5, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='right')
    tk.Button(foot, text='Hủy', command=lambda: (w.destroy(), setattr(ui, 'perf_win', None)),
              bg=p['card_bg'], fg=p['text_primary'], bd=0, relief='flat', padx=10, pady=5, cursor='hand2').pack(side='right', padx=6)
