"""DM Tool • NVIDIA Smart Performance & HardwareManager (Real CPU/16GB RAM/8GB VRAM Adaptive Orchestrator).
- Non-blocking hardware discovery on startup (CPU, RAM, NVIDIA GPU, Driver, VRAM, NVDEC/NVENC codecs)
- Dynamic RAM cache budgets (reserving 3-4GB for OS on 16GB systems) & Dynamic VRAM reserve (1.5-2GB for Player on 8GB VRAM)
- 4 Orchestration Modes: Điều phối tự động / Ưu tiên Preview / Ưu tiên AI / Ưu tiên Export
- Throttled background nvidia-smi + Win32 GetSystemTimes telemetry (ZERO UI thread stalls)
- Real NVDEC codec validation & 4 NVENC/CPU Export profiles."""
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import subprocess
import threading
import time

DM_DIR = Path.home() / '.dm_editor'
HW_PREFS_PATH = DM_DIR / 'hardware_perf_prefs.json'

ORCHESTRATION_MODES = (
    'Điều phối tự động',
    'Ưu tiên Preview',
    'Ưu tiên AI',
    'Ưu tiên Export',
)

NVENC_EXPORT_PROFILES = {
    'NVIDIA GPU – Cân bằng': {'vcodec': 'h264_nvenc', 'preset': 'p4', 'cq': 21, 'aq': True},
    'NVIDIA GPU – Chất lượng cao': {'vcodec': 'h264_nvenc', 'preset': 'p6', 'cq': 18, 'aq': True},
    'NVIDIA GPU – Tốc độ cao': {'vcodec': 'h264_nvenc', 'preset': 'p1', 'cq': 24, 'aq': False},
    'CPU Software Encoding': {'vcodec': 'libx264', 'preset': 'medium', 'crf': 20, 'aq': False},
}

_CUVID_TO_CODEC = {
    'h264_cuvid': 'h264',
    'hevc_cuvid': 'hevc',
    'av1_cuvid': 'av1',
    'vp9_cuvid': 'vp9',
    'vp8_cuvid': 'vp8',
    'mpeg2_cuvid': 'mpeg2video',
    'mpeg4_cuvid': 'mpeg4',
    'mjpeg_cuvid': 'mjpeg',
    'vc1_cuvid': 'vc1',
}


class _FILETIME(ctypes.Structure):
    _fields_ = [('dwLowDateTime', wintypes.DWORD), ('dwHighDateTime', wintypes.DWORD)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', wintypes.DWORD), ('dwMemoryLoad', wintypes.DWORD),
        ('ullTotalPhys', ctypes.c_uint64), ('ullAvailPhys', ctypes.c_uint64),
        ('ullTotalPageFile', ctypes.c_uint64), ('ullAvailPageFile', ctypes.c_uint64),
        ('ullTotalVirtual', ctypes.c_uint64), ('ullAvailVirtual', ctypes.c_uint64),
        ('ullAvailExtendedVirtual', ctypes.c_uint64),
    ]


def _ft_to_int(ft: _FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def _run_quiet(cmd, timeout=4.0) -> str:
    try:
        p = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='replace', timeout=timeout,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        return p.stdout if p.returncode == 0 else ''
    except Exception:
        return ''


def load_hw_prefs(path=None) -> dict:
    p = Path(path or HW_PREFS_PATH)
    if p.is_file():
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {'mode': 'Điều phối tự động'}


def save_hw_prefs(data: dict, path=None):
    p = Path(path or HW_PREFS_PATH)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(p)
    except Exception:
        pass


class HardwareManager:
    """Real-hardware adaptive resource manager for CPU, 16GB RAM, and NVIDIA 8GB VRAM."""

    def __init__(self, async_probe=True):
        self._lock = threading.Lock()
        self.prefs = load_hw_prefs()
        self.mode = self.prefs.get('mode', 'Điều phối tự động')
        if self.mode not in ORCHESTRATION_MODES:
            self.mode = 'Điều phối tự động'

        # Static hardware identity (populated asynchronously so startup UI never stalls!)
        self.cpu_name = os.environ.get('PROCESSOR_IDENTIFIER', 'CPU')
        self.cpu_cores = max(1, (os.cpu_count() or 4) // 2)
        self.cpu_threads = max(1, os.cpu_count() or 4)
        self.gpu_name = 'Đang phát hiện…'
        self.gpu_driver = ''
        self.has_nvidia = False
        self.nvenc_encoders = []   # e.g. ['h264_nvenc', 'hevc_nvenc', 'av1_nvenc']
        self.nvdec_codecs = set()  # e.g. {'h264', 'hevc', 'av1', 'vp9'}
        self.hwaccels = set()
        self.probe_ready = False

        # Live telemetry (throttled background refresh, never blocks UI!)
        self.cpu_pct = 0.0
        self.ram_total_gb = 16.0
        self.ram_used_gb = 0.0
        self.ram_free_gb = 4.0
        self.ram_pct = 0
        self.vram_total_mb = 0
        self.vram_used_mb = 0
        self.vram_free_mb = 0
        self.gpu_util_pct = 0
        self.nvdec_util_pct = 0
        self.nvenc_util_pct = 0
        self._last_cpu_times = None
        self._last_gpu_poll = 0.0
        self._gpu_polling = False

        # Instant RAM read (microseconds via Win32 GlobalMemoryStatusEx)
        self.refresh_ram_and_cpu()

        if async_probe:
            threading.Thread(target=self.probe_hardware_sync, name='dm_hw_probe', daemon=True).start()
        else:
            self.probe_hardware_sync()

    # ── FAST NON-BLOCKING TELEMETRY ──────────────────────────────────────────
    def refresh_ram_and_cpu(self):
        """Microsecond Win32 RAM + CPU usage read (safe to call on any thread)."""
        if os.name == 'nt':
            try:
                st = _MEMORYSTATUSEX()
                st.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                    self.ram_total_gb = st.ullTotalPhys / (1024 ** 3)
                    self.ram_free_gb = st.ullAvailPhys / (1024 ** 3)
                    self.ram_used_gb = max(0.0, self.ram_total_gb - self.ram_free_gb)
                    self.ram_pct = int(st.dwMemoryLoad)
            except Exception:
                pass
            try:
                idle, kern, user = _FILETIME(), _FILETIME(), _FILETIME()
                if ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
                    cur = (_ft_to_int(idle), _ft_to_int(kern), _ft_to_int(user))
                    if self._last_cpu_times is not None:
                        di = cur[0] - self._last_cpu_times[0]
                        dk = cur[1] - self._last_cpu_times[1]
                        du = cur[2] - self._last_cpu_times[2]
                        tot = dk + du
                        if tot > 0:
                            self.cpu_pct = max(0.0, min(100.0, (tot - di) * 100.0 / tot))
                    self._last_cpu_times = cur
            except Exception:
                pass

    def poll_nvidia_async(self, min_interval_s=2.0):
        """Throttled background nvidia-smi query (max once per 2s) — NEVER blocks UI thread (§11)."""
        now = time.monotonic()
        if not self.has_nvidia or self._gpu_polling or (now - self._last_gpu_poll) < min_interval_s:
            return
        self._gpu_polling = True
        self._last_gpu_poll = now

        def _work():
            try:
                out = _run_quiet([
                    'nvidia-smi',
                    '--query-gpu=name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,utilization.decoder,utilization.encoder',
                    '--format=csv,noheader,nounits',
                ], timeout=2.5)
                if out.strip():
                    parts = [x.strip() for x in out.strip().splitlines()[0].split(',')]
                    if len(parts) >= 8:
                        with self._lock:
                            self.gpu_name = parts[0]
                            self.gpu_driver = parts[1]
                            self.vram_total_mb = int(float(parts[2]))
                            self.vram_used_mb = int(float(parts[3]))
                            self.vram_free_mb = int(float(parts[4]))
                            self.gpu_util_pct = int(float(parts[5])) if parts[5].isdigit() else 0
                            self.nvdec_util_pct = int(float(parts[6])) if parts[6].isdigit() else 0
                            self.nvenc_util_pct = int(float(parts[7])) if parts[7].isdigit() else 0
            except Exception:
                pass
            finally:
                self._gpu_polling = False

        threading.Thread(target=_work, name='dm_nv_poll', daemon=True).start()

    # ── INITIAL HARDWARE & FFMPEG DISCOVERY (§01, §02, §10) ──────────────────
    def probe_hardware_sync(self):
        self.refresh_ram_and_cpu()
        # 1. CPU brand name via registry (instant, no slow WMI spawn!)
        if os.name == 'nt':
            try:
                import winreg
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\CentralProcessor\0') as k:
                    nm, _ = winreg.QueryValueEx(k, 'ProcessorNameString')
                    if nm:
                        self.cpu_name = str(nm).strip()
            except Exception:
                pass

        # 2. Real NVIDIA GPU & VRAM via nvidia-smi
        nv_out = _run_quiet([
            'nvidia-smi',
            '--query-gpu=name,driver_version,memory.total,memory.used,memory.free,utilization.gpu,utilization.decoder,utilization.encoder',
            '--format=csv,noheader,nounits',
        ], timeout=3.5)
        if nv_out.strip():
            parts = [x.strip() for x in nv_out.strip().splitlines()[0].split(',')]
            if len(parts) >= 5:
                self.has_nvidia = True
                self.gpu_name = parts[0]
                self.gpu_driver = parts[1]
                self.vram_total_mb = int(float(parts[2]))
                self.vram_used_mb = int(float(parts[3]))
                self.vram_free_mb = int(float(parts[4]))
                if len(parts) >= 8:
                    self.gpu_util_pct = int(float(parts[5])) if parts[5].isdigit() else 0
                    self.nvdec_util_pct = int(float(parts[6])) if parts[6].isdigit() else 0
                    self.nvenc_util_pct = int(float(parts[7])) if parts[7].isdigit() else 0
        else:
            self.has_nvidia = False
            self.gpu_name = 'Không phát hiện GPU NVIDIA (Chế độ CPU)'

        # 3. Actual FFmpeg binary hwaccels, NVENC encoders & NVDEC/CUVID decoders
        hwa = _run_quiet(['ffmpeg', '-hide_banner', '-hwaccels'], timeout=3.0)
        for line in hwa.splitlines():
            s = line.strip().lower()
            if s in ('cuda', 'd3d11va', 'd3d12va', 'dxva2', 'qsv', 'vulkan', 'opencl', 'amf'):
                self.hwaccels.add(s)

        if self.has_nvidia:
            enc_out = _run_quiet(['ffmpeg', '-hide_banner', '-encoders'], timeout=3.5)
            found_enc = []
            for e in ('h264_nvenc', 'hevc_nvenc', 'av1_nvenc'):
                if e in enc_out:
                    found_enc.append(e)
            self.nvenc_encoders = found_enc

            dec_out = _run_quiet(['ffmpeg', '-hide_banner', '-decoders'], timeout=3.5)
            for cuvid_name, std_codec in _CUVID_TO_CODEC.items():
                if cuvid_name in dec_out:
                    self.nvdec_codecs.add(std_codec)

        self.probe_ready = True

    # ── DYNAMIC RAM & VRAM BUDGETS (§05, §06) ────────────────────────────────
    def compute_ram_budget(self) -> dict:
        """Dynamic RAM cache budget tailored to actual physical RAM (reserves 3-4GB for OS on 16GB machines)."""
        self.refresh_ram_and_cpu()
        tot = max(4.0, self.ram_total_gb)
        free = max(0.0, self.ram_free_gb)
        os_reserve_gb = 3.5 if tot <= 18.0 else 4.0
        usable_mb = max(256.0, (free - max(1.0, os_reserve_gb * 0.5)) * 1024.0)

        if self.mode == 'Ưu tiên Preview':
            vid_cap, tw_cap = 1024, 512
        elif self.mode == 'Ưu tiên AI':
            vid_cap, tw_cap = 512, 256
        elif self.mode == 'Ưu tiên Export':
            vid_cap, tw_cap = 512, 256
        else:  # Điều phối tự động
            vid_cap, tw_cap = 768, 384

        pressure = (free < os_reserve_gb) or (self.ram_pct >= 85)
        if pressure:
            scale = max(0.35, min(0.75, free / max(1.0, os_reserve_gb)))
            vid_mb = int(max(256, min(vid_cap, vid_cap * scale, usable_mb * 0.6)))
            tw_mb = int(max(128, min(tw_cap, tw_cap * scale, usable_mb * 0.35)))
        else:
            vid_mb = int(min(vid_cap, max(512, usable_mb * 0.55)))
            tw_mb = int(min(tw_cap, max(256, usable_mb * 0.30)))

        return {
            'os_reserve_gb': os_reserve_gb,
            'video_cache_mb': vid_mb,
            'thumb_wave_cache_mb': tw_mb,
            'ram_pressure': pressure,
            'ram_free_gb': round(free, 2),
        }

    def compute_vram_budget(self) -> dict:
        """Dynamic NVIDIA VRAM budget (maintains 1.5-2GB reserve for Player on 8GB VRAM §06)."""
        if not self.has_nvidia or self.vram_total_mb <= 0:
            return {
                'vram_total_mb': 0, 'vram_used_mb': 0, 'vram_free_mb': 0,
                'player_reserve_mb': 0, 'ai_budget_mb': 0, 'vram_pressure': False,
            }
        tot = self.vram_total_mb
        free = self.vram_free_mb
        # Reserve 1.5-2.0GB on 8GB cards to prevent Player stalls & CUDA OOM
        if self.mode == 'Ưu tiên Preview':
            reserve_mb = 2048
        elif self.mode == 'Ưu tiên AI':
            reserve_mb = 1280
        else:
            reserve_mb = 1792 if tot >= 7500 else max(768, int(tot * 0.22))
        ai_budget = max(0, free - reserve_mb)
        pressure = (free < reserve_mb) or (self.vram_used_mb > tot * 0.85)
        return {
            'vram_total_mb': tot,
            'vram_used_mb': self.vram_used_mb,
            'vram_free_mb': free,
            'player_reserve_mb': reserve_mb,
            'ai_budget_mb': ai_budget,
            'vram_pressure': pressure,
        }

    # ── NVDEC & LOCAL AI ROUTING (§03, §07, §08) ─────────────────────────────
    def nvdec_args_for_codec(self, codec_name: str = 'h264', cuda_output: bool = False) -> list:
        """Return safe NVDEC FFmpeg input args ONLY if GPU + codec + VRAM headroom support it (§03)."""
        cod = (codec_name or '').strip().lower()
        if not self.has_nvidia or 'cuda' not in self.hwaccels:
            return []
        if cod and cod not in self.nvdec_codecs:
            return []
        vb = self.compute_vram_budget()
        if vb['vram_free_mb'] < 512:
            return []
        args = ['-hwaccel', 'cuda']
        if cuda_output:
            args += ['-hwaccel_output_format', 'cuda']
        return args

    def recommended_local_ai_device(self, model_vram_mb=1400, preview_playing=False) -> dict:
        """Decide CUDA vs CPU + compute_type for local Faster-Whisper/TTS without CUDA OOM (§06, §08)."""
        vb = self.compute_vram_budget()
        rb = self.compute_ram_budget()
        if self.mode == 'Ưu tiên Preview' and preview_playing:
            return {
                'device': 'cpu', 'compute_type': 'int8',
                'workers': max(1, min(4, self.cpu_threads // 4)),
                'reason': 'Đang ở chế độ Ưu tiên Preview — giữ GPU cho Player.',
            }
        if self.has_nvidia and vb['ai_budget_mb'] >= model_vram_mb:
            return {
                'device': 'cuda', 'compute_type': 'float16',
                'workers': 1,
                'reason': f"NVIDIA {self.gpu_name} đủ VRAM khả dụng ({vb['vram_free_mb']} MiB trống).",
            }
        if self.has_nvidia and vb['vram_free_mb'] >= 1200 and self.mode == 'Ưu tiên AI':
            return {
                'device': 'cuda', 'compute_type': 'int8_float16',
                'workers': 1,
                'reason': f"Dùng int8_float16 trên GPU để tiết kiệm VRAM ({vb['vram_free_mb']} MiB trống).",
            }
        return {
            'device': 'cpu', 'compute_type': 'int8',
            'workers': max(1, min(6, self.cpu_threads // 3)) if not rb['ram_pressure'] else 2,
            'reason': f"Chuyển CPU an toàn để tránh CUDA OOM (VRAM trống: {vb['vram_free_mb']} MiB).",
        }

    def available_export_profiles(self) -> list:
        """Return ONLY export profiles supported by actual hardware & FFmpeg binary (§10)."""
        out = []
        if self.has_nvidia and self.nvenc_encoders:
            for name in ('NVIDIA GPU – Cân bằng', 'NVIDIA GPU – Chất lượng cao', 'NVIDIA GPU – Tốc độ cao'):
                out.append((name, dict(NVENC_EXPORT_PROFILES[name])))
        out.append(('CPU Software Encoding', dict(NVENC_EXPORT_PROFILES['CPU Software Encoding'])))
        return out

    def set_mode(self, mode: str):
        if mode in ORCHESTRATION_MODES:
            self.mode = mode
            self.prefs['mode'] = mode
            save_hw_prefs(self.prefs)

    def summary_dict(self) -> dict:
        rb = self.compute_ram_budget()
        vb = self.compute_vram_budget()
        return {
            'mode': self.mode,
            'cpu_name': self.cpu_name,
            'cpu_cores': self.cpu_cores,
            'cpu_threads': self.cpu_threads,
            'cpu_pct': round(self.cpu_pct, 1),
            'ram_used_gb': round(self.ram_used_gb, 2),
            'ram_total_gb': round(self.ram_total_gb, 2),
            'ram_free_gb': rb['ram_free_gb'],
            'ram_pct': self.ram_pct,
            'ram_budget': rb,
            'has_nvidia': self.has_nvidia,
            'gpu_name': self.gpu_name,
            'gpu_driver': self.gpu_driver,
            'gpu_util_pct': self.gpu_util_pct,
            'nvdec_util_pct': self.nvdec_util_pct,
            'nvenc_util_pct': self.nvenc_util_pct,
            'nvenc_encoders': list(self.nvenc_encoders),
            'nvdec_codecs': sorted(self.nvdec_codecs),
            'vram_budget': vb,
        }
