"""TunVN Smart Sub Remover — Hardware Device Manager (§15).
Detects real CPU, RAM, NVIDIA GPU / VRAM, CUDA availability, and adaptive batch/ROI settings."""
import ctypes
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import psutil
except Exception:
    psutil = None


def get_ram_gb():
    if psutil is not None:
        vm = psutil.virtual_memory()
        return round(vm.total / (1024 ** 3), 2), round(vm.available / (1024 ** 3), 2)
    if sys.platform == 'win32':
        class _MEM(ctypes.Structure):
            _fields_ = [
                ('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                ('ullTotalPhys', ctypes.c_ulonglong), ('ullAvailPhys', ctypes.c_ulonglong),
                ('ullTotalPageFile', ctypes.c_ulonglong), ('ullAvailPageFile', ctypes.c_ulonglong),
                ('ullTotalVirtual', ctypes.c_ulonglong), ('ullAvailVirtual', ctypes.c_ulonglong),
                ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
            ]
        st = _MEM()
        st.dwLength = ctypes.sizeof(_MEM)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
            return round(st.ullTotalPhys / (1024 ** 3), 2), round(st.ullAvailPhys / (1024 ** 3), 2)
    return 0.0, 0.0


def query_nvidia_gpu():
    if not shutil.which('nvidia-smi'):
        return None
    try:
        out = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=name,driver_version,memory.total,memory.free', '--format=csv,noheader,nounits'],
            text=True, encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=4,
        ).strip().splitlines()
        if out:
            parts = [x.strip() for x in out[0].split(',')]
            if len(parts) >= 4:
                return {
                    'name': parts[0],
                    'driver': parts[1],
                    'vram_total_mb': int(float(parts[2])),
                    'vram_free_mb': int(float(parts[3])),
                }
    except Exception:
        pass
    return None


def find_subremover_python(app_root=None):
    """Locate isolated runtime/subremover/Scripts/python.exe if available (has PyTorch CUDA)."""
    roots = []
    if app_root:
        roots.append(Path(app_root))
    roots.append(Path(__file__).resolve().parents[2])
    if getattr(sys, 'frozen', False):
        roots.insert(0, Path(sys.executable).resolve().parent)
        roots.append(Path(sys.executable).resolve().parent.parent)
    for r in roots:
        cand = r / 'runtime' / 'subremover' / 'Scripts' / 'python.exe'
        if cand.is_file():
            return str(cand)
    return ''


class DeviceManager:
    """Real hardware inspector and adaptive VRAM/RAM budget planner for Smart Sub Remover."""

    def __init__(self, app_root=None, probe_torch=False, gpu_hint=None):
        self.app_root = Path(app_root) if app_root else Path(__file__).resolve().parents[2]
        self.cpu_name = platform.processor() or 'Unknown CPU'
        self.cpu_cores = os.cpu_count() or 4
        self.ram_total_gb, self.ram_free_gb = get_ram_gb()
        if isinstance(gpu_hint, dict) and gpu_hint.get('name'):
            self.gpu = dict(gpu_hint)
        else:
            self.gpu = query_nvidia_gpu()
        self.subremover_py = find_subremover_python(self.app_root)
        self.torch_cuda = False
        self.cuda_name = ''
        if probe_torch or 'torch' in sys.modules:
            self._probe_torch()

    def _probe_torch(self):
        try:
            import torch
            if torch.cuda.is_available():
                self.torch_cuda = True
                self.cuda_name = torch.cuda.get_device_name(0)
        except Exception:
            pass

    def recommended_device(self, user_choice='Auto'):
        c = (user_choice or 'Auto').strip()
        if c == 'CPU':
            return 'cpu'
        if c in ('CUDA', 'GPU') and (self.torch_cuda or (self.gpu and self.subremover_py)):
            return 'cuda'
        if self.torch_cuda or (self.gpu and self.subremover_py):
            return 'cuda'
        return 'cpu'

    def adaptive_limits(self, device='cpu', mode='Cân bằng'):
        """Compute safe batch window, neighbor stride & scan FPS for current hardware."""
        vram_free = self.gpu['vram_free_mb'] if self.gpu else 0
        if device == 'cuda' and vram_free >= 4000:
            win = 30 if mode == 'Chất lượng' else (20 if mode == 'Cân bằng' else 15)
            stride = 5
            scan_fps = 10.0 if mode == 'Chất lượng' else (6.0 if mode == 'Cân bằng' else 4.0)
        elif device == 'cuda' and vram_free >= 2000:
            win = 12
            stride = 4
            scan_fps = 5.0
        else:
            win = 10 if mode == 'Chất lượng' else 8
            stride = 3
            scan_fps = 5.0 if mode == 'Chất lượng' else 3.0
        return {'window_frames': win, 'neighbor_stride': stride, 'ref_length': 10, 'scan_fps': scan_fps}

    def summary_text(self):
        ram_t, ram_f = get_ram_gb()
        if self.gpu:
            g = self.gpu
            cuda_tag = 'CUDA sẵn sàng' if (self.torch_cuda or self.subremover_py) else 'CPU fallback'
            return f"{g['name']} ({g['vram_free_mb']}/{g['vram_total_mb']} MiB VRAM · {cuda_tag}) • RAM {ram_f:.1f}/{ram_t:.1f} GB"
        return f"CPU {self.cpu_cores} luồng • RAM {ram_f:.1f}/{ram_t:.1f} GB"
