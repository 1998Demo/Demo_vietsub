"""TunVN — Anti-Flicker Engine, Native Win32 Window Move, Appearance Preferences & UI Diagnostics.

Provides:
- Win32RedrawGuard: atomic WM_SETREDRAW(False/True) + RedrawWindow batching (guaranteed restore on exception)
- native_system_move(): OS-native WM_NCLBUTTONDOWN(HTCAPTION) window drag (zero Tk geometry() flicker, Snap Layout)
- Appearance & Motion Preferences (§12) persisted in ~/.dm_editor/ui_perf_prefs.json
- UIPerfDiagnostics (§15): tab switch timing, draw/repaint counters, widget counts, RAM MB, stall buckets (>16.67/33.33/50/100ms)
"""
from collections import deque
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import ttk

UI_PERF_PREFS_PATH = Path.home() / '.dm_editor' / 'ui_perf_prefs.json'

DEFAULT_UI_PREFS = {
    'smooth_motion': True,      # Hiệu ứng chuyển động nhẹ
    'optimize_display': True,   # Tối ưu hiển thị (Chống nhấp nháy)
    'reduce_motion': False,     # Giảm chuyển động
    'disable_all_fx': False,    # Tắt toàn bộ hiệu ứng giao diện
    'dev_diagnostics': False,   # Chế độ chẩn đoán hiệu suất UI
}

WM_SETREDRAW = 0x000B
WM_NCLBUTTONDOWN = 0x00A1
HTCAPTION = 2
RDW_INVALIDATE = 0x0001
RDW_ERASE = 0x0004
RDW_ALLCHILDREN = 0x0080
RDW_UPDATENOW = 0x0100
RDW_FRAME = 0x0400


def load_ui_perf_prefs():
    d = dict(DEFAULT_UI_PREFS)
    try:
        if UI_PERF_PREFS_PATH.is_file():
            raw = json.loads(UI_PERF_PREFS_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k in d:
                    if k in raw:
                        d[k] = bool(raw[k])
    except Exception:
        pass
    return d


def save_ui_perf_prefs(cfg):
    try:
        UI_PERF_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
        out = {k: bool(cfg.get(k, DEFAULT_UI_PREFS[k])) for k in DEFAULT_UI_PREFS}
        tmp = UI_PERF_PREFS_PATH.with_suffix('.tmp')
        tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(UI_PERF_PREFS_PATH)
    except Exception:
        pass


_U32 = None


def _get_u32():
    """Return a private 64-bit-safe user32 WinDLL with explicit argtypes/restype (prevents 0xC0000005 HWND truncation)."""
    global _U32
    if _U32 is not None:
        return _U32
    if sys.platform != 'win32':
        return None
    u = ctypes.WinDLL('user32', use_last_error=True)
    u.GetParent.argtypes = [wintypes.HWND]
    u.GetParent.restype = wintypes.HWND
    u.IsWindow.argtypes = [wintypes.HWND]
    u.IsWindow.restype = wintypes.BOOL
    u.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.SendMessageW.restype = ctypes.c_ssize_t
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    u.PostMessageW.restype = wintypes.BOOL
    u.RedrawWindow.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    u.RedrawWindow.restype = wintypes.BOOL
    u.ReleaseCapture.argtypes = []
    u.ReleaseCapture.restype = wintypes.BOOL
    u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    u.SetWindowLongW.restype = ctypes.c_long
    u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    u.SetWindowPos.restype = wintypes.BOOL
    u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    u.ShowWindow.restype = wintypes.BOOL
    u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    u.MonitorFromWindow.restype = wintypes.HMONITOR
    u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
    u.GetMonitorInfoW.restype = wintypes.BOOL
    _U32 = u
    return u


def get_win32_hwnd(root):
    if sys.platform != 'win32' or root is None:
        return 0
    try:
        if not root.winfo_exists():
            return 0
        wid = root.winfo_id()
        if not wid:
            return 0
        u = _get_u32()
        if u is None:
            return 0
        parent = u.GetParent(wid)
        hwnd = int(parent or wid)
        return hwnd if (hwnd and u.IsWindow(hwnd)) else 0
    except Exception:
        return 0


@contextmanager
def win32_redraw_batch(root, enabled=True):
    """Suspend OS window repainting during bulk widget/theme updates and flush atomically.
    Always restores WM_SETREDRAW(True) even if an exception occurs."""
    if not enabled or sys.platform != 'win32' or root is None:
        yield
        return
    hwnd = get_win32_hwnd(root)
    u32 = _get_u32()
    if not hwnd or u32 is None:
        yield
        return
    locked = False
    try:
        u32.SendMessageW(hwnd, WM_SETREDRAW, 0, 0)
        locked = True
        yield
    finally:
        if locked:
            try:
                if u32.IsWindow(hwnd):
                    u32.SendMessageW(hwnd, WM_SETREDRAW, 1, 0)
                    u32.RedrawWindow(hwnd, None, None, RDW_INVALIDATE | RDW_FRAME | RDW_ALLCHILDREN)
            except Exception:
                pass


def native_system_move(root):
    """Trigger asynchronous OS-native Windows DWM window drag (ReleaseCapture + PostMessageW WM_NCLBUTTONDOWN/HTCAPTION).
    Uses PostMessageW instead of blocking SendMessageW to avoid re-entrant Tcl/Tk stack corruption."""
    if sys.platform != 'win32' or root is None:
        return False
    hwnd = get_win32_hwnd(root)
    u32 = _get_u32()
    if not hwnd or u32 is None:
        return False
    try:
        u32.ReleaseCapture()
        return bool(u32.PostMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0))
    except Exception:
        return False


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
    _fields_ = [
        ('cb', ctypes.c_ulong),
        ('PageFaultCount', ctypes.c_ulong),
        ('PeakWorkingSetSize', ctypes.c_size_t),
        ('WorkingSetSize', ctypes.c_size_t),
        ('QuotaPeakPagedPoolUsage', ctypes.c_size_t),
        ('QuotaPagedPoolUsage', ctypes.c_size_t),
        ('QuotaPeakNonPagedPoolUsage', ctypes.c_size_t),
        ('QuotaNonPagedPoolUsage', ctypes.c_size_t),
        ('PagefileUsage', ctypes.c_size_t),
        ('PeakPagefileUsage', ctypes.c_size_t),
    ]


def get_process_ram_mb():
    """Return current process Working Set RSS in MB (64-bit safe on Windows)."""
    if sys.platform != 'win32':
        return 0.0
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        fn = getattr(k32, 'K32GetProcessMemoryInfo', None)
        if fn is None:
            fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(_PROCESS_MEMORY_COUNTERS), ctypes.c_ulong]
        fn.restype = ctypes.c_int
        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return round(pmc.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        pass
    return 0.0


def count_widgets_recursive(widget):
    if widget is None:
        return 0
    total = 1
    try:
        for ch in widget.winfo_children():
            total += count_widgets_recursive(ch)
    except tk.TclError:
        pass
    return total


class UIPerfDiagnostics:
    """Lightweight developer diagnostics tracker for UI responsiveness & anti-flicker verification."""

    def __init__(self, prefs=None):
        self.prefs = dict(DEFAULT_UI_PREFS if prefs is None else prefs)
        self.tab_switches = 0
        self.last_tab_ms = 0.0
        self.avg_tab_ms = 0.0
        self._tab_samples = deque(maxlen=200)
        self.timeline_draws = 0
        self.player_paints = 0
        self.layout_passes = 0
        self.theme_applies = 0
        self.stalls = {
            'gt_16ms': 0,
            'gt_33ms': 0,
            'gt_50ms': 0,
            'gt_100ms': 0,
        }
        self.recent_stalls = deque(maxlen=50)

    def record_op(self, name, elapsed_ms):
        ms = float(elapsed_ms)
        if name.startswith('tab:'):
            self.tab_switches += 1
            self.last_tab_ms = ms
            self._tab_samples.append(ms)
            self.avg_tab_ms = sum(self._tab_samples) / len(self._tab_samples)
        elif name == 'timeline_draw':
            self.timeline_draws += 1
        elif name == 'player_paint':
            self.player_paints += 1
        elif name == 'layout':
            self.layout_passes += 1
        elif name == 'theme_apply':
            self.theme_applies += 1

        if ms > 16.67:
            self.stalls['gt_16ms'] += 1
            if ms > 33.33:
                self.stalls['gt_33ms'] += 1
            if ms > 50.0:
                self.stalls['gt_50ms'] += 1
            if ms > 100.0:
                self.stalls['gt_100ms'] += 1
            if self.prefs.get('dev_diagnostics', False):
                self.recent_stalls.append((time.strftime('%H:%M:%S'), name, round(ms, 2)))

    def snapshot(self, root=None):
        return {
            'tab_switches': self.tab_switches,
            'last_tab_ms': round(self.last_tab_ms, 2),
            'avg_tab_ms': round(self.avg_tab_ms, 2),
            'timeline_draws': self.timeline_draws,
            'player_paints': self.player_paints,
            'layout_passes': self.layout_passes,
            'theme_applies': self.theme_applies,
            'widgets': count_widgets_recursive(root) if root is not None else 0,
            'ram_mb': get_process_ram_mb(),
            'stalls': dict(self.stalls),
            'recent_stalls': list(self.recent_stalls),
        }


def open_appearance_perf_dialog(ui):
    """Settings > Giao diện & Hiệu suất hiển thị (§12 Motion/Anti-Flicker + §15 Dev Diagnostics)."""
    old = getattr(ui, '_ui_perf_dlg', None)
    if old and old.winfo_exists():
        old.lift()
        return
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Giao diện & Hiệu suất hiển thị — TunVN')
    win.geometry('520x460')
    win.minsize(460, 400)
    win.transient(ui.r)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)
    ui._ui_perf_dlg = win

    body = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    body.pack(fill='both', expand=True)

    tk.Label(
        body, text='Cài đặt Giao diện & Chống nhấp nháy',
        bg=p['modal_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -13),
    ).pack(anchor='w', pady=(0, 8))

    prefs = getattr(ui, 'ui_perf_prefs', load_ui_perf_prefs())
    vars_map = {}
    opts = [
        ('smooth_motion', 'Hiệu ứng chuyển động nhẹ (không ảnh hưởng hiệu ứng video)'),
        ('optimize_display', 'Tối ưu hiển thị (Chống nhấp nháy & khóa vẽ theo đợt)'),
        ('reduce_motion', 'Giảm chuyển động giao diện'),
        ('disable_all_fx', 'Tắt toàn bộ hiệu ứng giao diện (chuyển tab tức thời)'),
        ('dev_diagnostics', 'Bật ghi nhận chẩn đoán hiệu suất UI (>16.67ms / >33.33ms / >50ms / >100ms)'),
    ]
    for key, label_txt in opts:
        v = tk.BooleanVar(value=bool(prefs.get(key, DEFAULT_UI_PREFS[key])))
        vars_map[key] = v
        cb = tk.Checkbutton(
            body, text=label_txt, variable=v,
            bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
            activebackground=p['modal_bg'], activeforeground=p['text_primary'],
            font=('Segoe UI', -11), anchor='w',
        )
        cb.pack(fill='x', pady=2)

    tk.Label(
        body, text='Thông số chẩn đoán UI thực tế:',
        bg=p['modal_bg'], fg=p['accent'], font=('Segoe UI Semibold', -11),
    ).pack(anchor='w', pady=(10, 4))

    info_box = tk.Text(
        body, height=10, bg=p['input_bg'], fg=p['text_primary'],
        bd=0, highlightthickness=1, highlightbackground=p['border_secondary'],
        font=('Consolas', -10), padx=8, pady=6,
    )
    info_box.pack(fill='both', expand=True)

    def refresh_stats():
        diag = getattr(ui, 'ui_diag', None)
        snap = diag.snapshot(ui.r) if diag else {}
        st = snap.get('stalls', {})
        lines = [
            f"Số lần chuyển tab:  {snap.get('tab_switches', 0)}  |  Gần nhất: {snap.get('last_tab_ms', 0)} ms  |  TB: {snap.get('avg_tab_ms', 0)} ms",
            f"Timeline redraws:   {snap.get('timeline_draws', 0)}  |  Player paints: {snap.get('player_paints', 0)}  |  Theme applies: {snap.get('theme_applies', 0)}",
            f"Widget đang sống:   {snap.get('widgets', 0)}  |  RAM tiến trình: {snap.get('ram_mb', 0)} MB",
            f"UI Stall (>16.67ms): {st.get('gt_16ms', 0)} | >33.33ms: {st.get('gt_33ms', 0)} | >50ms: {st.get('gt_50ms', 0)} | >100ms: {st.get('gt_100ms', 0)}",
        ]
        recent = snap.get('recent_stalls', [])[-6:]
        if recent:
            lines.append('--- Stall gần nhất ---')
            for ts, op, ms in recent:
                lines.append(f'  [{ts}] {op}: {ms} ms')
        info_box.configure(state='normal')
        info_box.delete('1.0', 'end')
        info_box.insert('1.0', '\n'.join(lines))
        info_box.configure(state='disabled')

    refresh_stats()

    foot = tk.Frame(body, bg=p['modal_bg'])
    foot.pack(fill='x', pady=(10, 0))

    def save_apply():
        new_p = {k: v.get() for k, v in vars_map.items()}
        if new_p['disable_all_fx']:
            new_p['smooth_motion'] = False
            new_p['reduce_motion'] = True
        ui.ui_perf_prefs = new_p
        if hasattr(ui, 'ui_diag'):
            ui.ui_diag.prefs = dict(new_p)
        if hasattr(ui, 'icon_mgr'):
            ui.icon_mgr.cfg['hover_effect'] = (not new_p['disable_all_fx'])
        save_ui_perf_prefs(new_p)
        ui.status('Đã lưu cấu hình Giao diện & Chống nhấp nháy')
        win.destroy()

    tk.Button(
        foot, text='Làm mới số liệu', command=refresh_stats,
        bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2',
    ).pack(side='left')
    tk.Button(
        foot, text='Đóng', command=win.destroy,
        bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2',
    ).pack(side='right', padx=(6, 0))
    tk.Button(
        foot, text='Lưu & Áp dụng', command=save_apply,
        bg=p['accent'], fg=p['active_button_text'], bd=0, padx=12, pady=5, cursor='hand2',
        font=('Segoe UI Semibold', -11),
    ).pack(side='right')
