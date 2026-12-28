"""TunVN • Production Crash & Diagnostic Logging System (%LOCALAPPDATA%/TunVN/logs/).
- Rotating logs (2 MB x 3 backups): application.log, crash.log, renderer.log, worker.log, performance.log
- Enables Python faulthandler for native 0xC0000005 / SIGSEGV crash capture
- Installs sys.excepthook, threading.excepthook, and Tk report_callback_exception
- Automatically scrubs API keys, Bearer tokens, and secrets before writing to disk."""
import faulthandler
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
import sys
import threading
import time
import traceback

import version_info

_SECRET_RE = re.compile(
    r'(AIza[0-9A-Za-z\-_]{20,}|sk-[0-9A-Za-z\-_]{16,}|Bearer\s+[0-9A-Za-z\.\-_]{12,}|"api_key"\s*:\s*"[^"]+"|x-goog-api-key["\']?\s*[:=]\s*["\']?[^\s"\',]+)',
    re.IGNORECASE,
)

_LOG_DIR = None
_LOGGERS = {}
_FAULT_FH = None
_CONTEXT_PROVIDER = None
_LAST_ACTION = {'action': 'startup', 'tab': 'Editor', 'ts': 0.0}


def get_logs_dir():
    global _LOG_DIR
    if _LOG_DIR is not None:
        return _LOG_DIR
    base = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
    d = base / 'TunVN' / 'logs'
    try:
        d.mkdir(parents=True, exist_ok=True)
    except Exception:
        d = Path.home() / '.dm_editor' / 'logs'
        d.mkdir(parents=True, exist_ok=True)
    _LOG_DIR = d
    return d


def scrub_secrets(text):
    if not text:
        return ''
    return _SECRET_RE.sub('[REDACTED]', str(text))


def get_logger(name='application'):
    if name in _LOGGERS:
        return _LOGGERS[name]
    lg = logging.getLogger(f'tunvn.{name}')
    lg.setLevel(logging.INFO)
    lg.propagate = False
    if not lg.handlers:
        try:
            fp = get_logs_dir() / f'{name}.log'
            h = RotatingFileHandler(str(fp), maxBytes=2 * 1024 * 1024, backupCount=3, encoding='utf-8')
            h.setFormatter(logging.Formatter('%(asctime)s [%(levelname)s] [T-%(thread)d] %(message)s'))
            lg.addHandler(h)
        except Exception:
            lg.addHandler(logging.NullHandler())
    _LOGGERS[name] = lg
    return lg


def set_last_action(action, tab=None):
    _LAST_ACTION['action'] = str(action or '')[:120]
    if tab is not None:
        _LAST_ACTION['tab'] = str(tab)[:40]
    _LAST_ACTION['ts'] = time.time()


def register_context_provider(fn):
    global _CONTEXT_PROVIDER
    _CONTEXT_PROVIDER = fn


def _collect_runtime_context():
    meta = version_info.load_version_meta()
    ctx = {
        'version': meta.get('version', '?'),
        'commit': meta.get('commit', ''),
        'tab': _LAST_ACTION.get('tab', '?'),
        'last_action': _LAST_ACTION.get('action', '?'),
        'thread': threading.current_thread().name,
        'tid': threading.get_ident(),
    }
    if callable(_CONTEXT_PROVIDER):
        try:
            extra = _CONTEXT_PROVIDER()
            if isinstance(extra, dict):
                ctx.update(extra)
        except Exception:
            pass
    return ctx


def log_event(channel, message, level='info'):
    lg = get_logger(channel)
    clean = scrub_secrets(message)
    getattr(lg, level, lg.info)(clean)


def log_exception(tag, exc_type, exc_value, exc_tb):
    tb_txt = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
    ctx = _collect_runtime_context()
    header = (
        f'[{tag}] version={ctx.get("version")} tab={ctx.get("tab")} '
        f'last_action={ctx.get("last_action")} player={ctx.get("player_state", "?")} '
        f'preview={ctx.get("preview_res", "?")} ram_mb={ctx.get("ram_mb", "?")} '
        f'thread={ctx.get("thread")}({ctx.get("tid")})'
    )
    msg = scrub_secrets(f'{header}\n{tb_txt}')
    get_logger('crash').error(msg)
    get_logger('application').error(f'{header} | {scrub_secrets(str(exc_value))}')


def init_crash_logging(root=None):
    """Initialize rotating logs, native faulthandler, sys/threading hooks, and Tk callback guard."""
    global _FAULT_FH
    d = get_logs_dir()
    # Ensure all 5 standard log files exist on disk
    for ch in ('application', 'crash', 'renderer', 'worker', 'performance'):
        get_logger(ch)

    # Enable native faulthandler to capture C-level Access Violations (0xC0000005 / SIGSEGV)
    if _FAULT_FH is None:
        try:
            _FAULT_FH = open(d / 'crash.log', 'a', encoding='utf-8')
            faulthandler.enable(file=_FAULT_FH, all_threads=True)
        except Exception:
            _FAULT_FH = None

    def _sys_hook(exc_type, exc_value, exc_tb):
        log_exception('UNHANDLED_EXCEPTION', exc_type, exc_value, exc_tb)

    def _thread_hook(args):
        log_exception(
            f'THREAD_EXCEPTION({getattr(args.thread, "name", "worker")})',
            args.exc_type, args.exc_value, args.exc_traceback,
        )

    sys.excepthook = _sys_hook
    if hasattr(threading, 'excepthook'):
        threading.excepthook = _thread_hook

    if root is not None:
        def _tk_callback_hook(exc_type, exc_value, exc_tb):
            log_exception('TK_CALLBACK_EXCEPTION', exc_type, exc_value, exc_tb)
            try:
                ed = getattr(root, 'editor', None)
                if ed is not None and hasattr(ed, 'status') and root.winfo_exists():
                    ed.status(f'Đã bắt lỗi an toàn: {str(exc_value)[:90]}')
            except Exception:
                pass
        root.report_callback_exception = _tk_callback_hook

    log_event('application', f'TunVN started | version={version_info.get_version_string()} | logs={d}')
    return d
