"""Unified version & runtime resource path resolver for DM Tun VN (dev & PyInstaller frozen TunVN.exe)."""
import json
import os
from pathlib import Path
import sys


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
