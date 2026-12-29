"""Unified version & runtime resource path resolver for DM Tun VN (dev & PyInstaller frozen TunVN.exe)."""
import ctypes
import json
import os
from pathlib import Path
import sys

APP_USER_MODEL_ID = 'TunVN.VideoEditor.Desktop'
_WIN32_HICON_CACHE = {}


def resource_path(relative_path):
    """Unified resource path resolver working in dev Python, Run.cmd, PyInstaller OneDir/OneFile,
    Desktop shortcuts, Unicode paths, and paths with spaces (independent of CWD)."""
    rel = Path(relative_path)
    for base in (get_bundle_dir(), get_app_root(), Path(__file__).resolve().parent):
        p = base / rel
        if p.exists():
            return p
    return get_bundle_dir() / rel


def get_app_icon_ico():
    """Return canonical TunVN.ico path (prefers assets/icons/TunVN.ico, falls back to assets/branding/icons/TunVN.ico)."""
    for rel in ('assets/icons/TunVN.ico', 'assets/branding/icons/TunVN.ico', 'assets/app.ico'):
        p = resource_path(rel)
        if p.is_file():
            return p
    return resource_path('assets/icons/TunVN.ico')


def get_app_icon_png():
    """Return canonical TunVN.png path (prefers assets/icons/TunVN.png, falls back to branding icon-256.png)."""
    for rel in ('assets/icons/TunVN.png', 'assets/branding/icons/icon-256.png', 'assets/branding/symbol/tv-symbol.png'):
        p = resource_path(rel)
        if p.is_file():
            return p
    return resource_path('assets/icons/TunVN.png')


def set_windows_app_user_model_id(app_id=APP_USER_MODEL_ID):
    """Set stable Windows AppUserModelID BEFORE creating the first Tk window so Taskbar uses TunVN branding."""
    if sys.platform != 'win32':
        return 0
    try:
        res = int(ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(str(app_id))))
        return res
    except Exception:
        return -1


def _load_win32_hicons(ico_path):
    """Load and cache Win32 HICON_SMALL and HICON_BIG handles from TunVN.ico (DPI-aware)."""
    key = str(Path(ico_path).resolve())
    cached = _WIN32_HICON_CACHE.get(key)
    if cached is not None:
        return cached
    if sys.platform != 'win32':
        return (0, 0)
    try:
        u32 = ctypes.windll.user32
        u32.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
        u32.LoadImageW.restype = ctypes.c_void_p
        IMAGE_ICON = 1
        LR_LOADFROMFILE = 0x00000010
        SM_CXICON = 11
        SM_CYICON = 12
        SM_CXSMICON = 49
        SM_CYSMICON = 50
        cx_big = max(32, int(u32.GetSystemMetrics(SM_CXICON) or 32))
        cy_big = max(32, int(u32.GetSystemMetrics(SM_CYICON) or 32))
        cx_sm = max(16, int(u32.GetSystemMetrics(SM_CXSMICON) or 16))
        cy_sm = max(16, int(u32.GetSystemMetrics(SM_CYSMICON) or 16))
        h_big = u32.LoadImageW(None, key, IMAGE_ICON, cx_big, cy_big, LR_LOADFROMFILE) or 0
        h_sm = u32.LoadImageW(None, key, IMAGE_ICON, cx_sm, cy_sm, LR_LOADFROMFILE) or 0
        if h_big or h_sm:
            _WIN32_HICON_CACHE[key] = (h_sm, h_big)
        return (h_sm, h_big)
    except Exception:
        return (0, 0)


def apply_win32_window_icon(win, ico_path=None, png_path=None, set_default=False):
    """Apply TunVN.ico + TunVN.png to any Tk/Toplevel window AND directly send Win32 WM_SETICON
    to the live HWND (survives overrideredirect(True), deiconify(), and Splash transitions)."""
    if win is None:
        return False
    ico = Path(ico_path) if ico_path else get_app_icon_ico()
    png = Path(png_path) if png_path else get_app_icon_png()
    ok = False
    try:
        import tkinter as tk
        if png.is_file():
            # Keep PhotoImage reference alive on the window for its entire lifetime
            ph = getattr(win, '_tunvn_app_icon', None)
            if ph is None:
                ph = tk.PhotoImage(file=str(png), master=win)
                win._tunvn_app_icon = ph
            win.iconphoto(bool(set_default), ph)
            ok = True
    except Exception:
        pass
    if sys.platform == 'win32' and ico.is_file():
        try:
            if set_default:
                win.iconbitmap(default=str(ico))
            win.iconbitmap(str(ico))
            ok = True
        except Exception:
            pass
        try:
            win.update_idletasks()
            wid = int(win.winfo_id())
            u32 = ctypes.windll.user32
            u32.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
            u32.SendMessageW.restype = ctypes.c_ssize_t
            parent = int(u32.GetParent(wid) or 0)
            root_anc = int(u32.GetAncestor(wid, 2) or 0)  # GA_ROOT = 2
            h_sm, h_big = _load_win32_hicons(ico)
            WM_SETICON = 0x0080
            for hwnd in {h for h in (wid, parent, root_anc) if h}:
                if h_sm:
                    u32.SendMessageW(hwnd, WM_SETICON, 0, h_sm)
                if h_big:
                    u32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
                ok = True
        except Exception:
            pass
    return ok


def get_app_root():
    """Return directory containing TunVN.exe (when frozen) or source root (when running from Python)."""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_bundle_dir():
    """Return PyInstaller _MEIPASS internal dir when frozen, else source root."""
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def get_resource_path(*parts):
    """Resolve bundled asset path cleanly in both dev and frozen PyInstaller modes."""
    for base in (get_bundle_dir(), get_app_root(), Path(__file__).resolve().parent):
        p = base.joinpath(*parts)
        if p.exists():
            return p
    return get_bundle_dir().joinpath(*parts)


def setup_frozen_environment():
    """Ensure TunVN/bin (ffmpeg, ffprobe, ffplay) is on PATH, UTF-8 is enabled, and stdout/stderr are never None in windowed EXE."""
    os.environ.setdefault('PYTHONUTF8', '1')
    # Prevent 'NoneType' object has no attribute 'write' crashes in --windowed PyInstaller EXE
    if sys.stdout is None:
        try:
            sys.stdout = open(os.devnull, 'w', encoding='utf-8')
        except Exception:
            pass
    if sys.stderr is None:
        try:
            sys.stderr = open(os.devnull, 'w', encoding='utf-8')
        except Exception:
            pass
    root = get_app_root()
    candidates = [root / 'bin', get_bundle_dir() / 'bin', root]
    cur_path = os.environ.get('PATH', '')
    add = [str(p) for p in candidates if p.is_dir() and str(p) not in cur_path]
    if add:
        os.environ['PATH'] = os.pathsep.join(add) + os.pathsep + cur_path


def load_version_meta():
    """Read unified version.json from TunVN root, PyInstaller bundle, or source root."""
    for base in (get_app_root(), get_bundle_dir(), Path(__file__).resolve().parent):
        vp = base / 'version.json'
        if vp.is_file():
            try:
                return json.loads(vp.read_text(encoding='utf-8'))
            except Exception:
                pass
    return {'app_name': 'TunVN', 'exe_name': 'TunVN.exe', 'version': '4.0.0', 'commit': '', 'branch': 'main'}


def get_models_root():
    """Find models/ directory reliably in both dev mode and frozen TunVN/TunVN.exe."""
    root = get_app_root()
    for cand in (root / 'models', root.parent / 'models', get_bundle_dir() / 'models', Path(__file__).resolve().parent / 'models'):
        if cand.is_dir():
            return cand
    return root / 'models'


def get_version_string():
    v = str(load_version_meta().get('version', '3.0.0')).lstrip('vV')
    return f'v{v}'
