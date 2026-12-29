"""TunVN • Centralized OllamaManager, In-App Qwen3 Model Manager & Dedicated Local AI Error Modals.
- Auto-detects Ollama binary (PATH + %LOCALAPPDATA%\\Programs\\Ollama + custom path)
- Silently launches `ollama serve` on 127.0.0.1:11434 (CREATE_NO_WINDOW, zero duplicate processes)
- Queries real /api/version, /api/tags, /api/ps (honest GPU/CPU/RAM status, NEVER hardcoded)
- Streams POST /api/pull with real %, MB downloaded/total, speed & ETA + disk space check
- Dedicated Local AI error dialogs (Not Installed / Not Running / Missing Model / OOM — ZERO Cloud quota buttons!)."""
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk
import webbrowser

OLLAMA_HOST = '127.0.0.1'
OLLAMA_PORT = 11434
OLLAMA_PREFS_PATH = Path.home() / '.dm_editor' / 'ollama_prefs.json'
OLLAMA_DOWNLOAD_URL = 'https://ollama.com/download/windows'

QWEN3_CATALOG = [
    {'id': 'qwen3:4b',  'name': 'Qwen3 4B – Tốc độ',       'est_gb': 2.6,  'min_ram_gb': 6,  'desc': 'Nhanh, nhẹ máy, phù hợp 8 GB RAM hoặc GPU 4–6 GB VRAM'},
    {'id': 'qwen3:8b',  'name': 'Qwen3 8B – Cân bằng',     'est_gb': 5.2,  'min_ram_gb': 10, 'desc': 'Cân bằng tốc độ & độ mượt phim Trung–Việt (khuyên dùng 8 GB VRAM / 16 GB RAM)'},
    {'id': 'qwen3:14b', 'name': 'Qwen3 14B – Chất lượng',  'est_gb': 9.3,  'min_ram_gb': 16, 'desc': 'Hiểu ngữ cảnh sâu, phù hợp 12–16 GB VRAM hoặc 24+ GB RAM'},
    {'id': 'qwen3:32b', 'name': 'Qwen3 32B – Nâng cao',    'est_gb': 20.2, 'min_ram_gb': 32, 'desc': 'Chất lượng cao nhất, yêu cầu 24+ GB VRAM hoặc 32+ GB RAM'},
]

ALLOWED_QWEN3_IDS = tuple(m['id'] for m in QWEN3_CATALOG)


class OllamaError(RuntimeError):
    def __init__(self, kind: str, message: str, model_id: str = ''):
        super().__init__(message)
        self.kind = kind  # not_installed | not_running | port_occupied | model_missing | oom | timeout | api_error
        self.model_id = model_id


def _load_prefs():
    if OLLAMA_PREFS_PATH.is_file():
        try:
            d = json.loads(OLLAMA_PREFS_PATH.read_text(encoding='utf-8'))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def _save_prefs(d):
    OLLAMA_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = OLLAMA_PREFS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(OLLAMA_PREFS_PATH)


class OllamaManager:
    """Thread-safe local Ollama lifecycle, hardware telemetry, keep-alive HTTP & TTL-cached probe manager."""

    def __init__(self):
        self._start_lock = threading.Lock()
        self._serve_proc = None
        self._local = threading.local()
        self._exe_cache = ('', 0.0)
        self._svc_cache = (None, 0.0)
        self._svc_lock = threading.Lock()

    def _get_conn(self, timeout: float):
        conn = getattr(self._local, 'conn', None)
        if conn is not None:
            try:
                if conn.sock is not None:
                    conn.timeout = timeout
                    conn.sock.settimeout(timeout)
                return conn
            except Exception:
                self._reset_conn()
        conn = http.client.HTTPConnection(OLLAMA_HOST, OLLAMA_PORT, timeout=timeout)
        self._local.conn = conn
        return conn

    def _reset_conn(self):
        conn = getattr(self._local, 'conn', None)
        self._local.conn = None
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    def invalidate_cache(self):
        with self._svc_lock:
            self._svc_cache = (None, 0.0)

    def find_ollama_exe(self, force: bool = False) -> str:
        """Locate ollama.exe via custom saved path, PATH (where.exe), or standard Windows install dirs (60s TTL)."""
        now = time.monotonic()
        if not force and self._exe_cache[1] > now:
            return self._exe_cache[0]
        saved = (_load_prefs().get('ollama_exe') or '').strip()
        if saved and Path(saved).is_file():
            self._exe_cache = (saved, now + 60.0)
            return saved
        found = shutil.which('ollama')
        if found and Path(found).is_file():
            self._exe_cache = (found, now + 60.0)
            return found
        candidates = [
            Path(os.environ.get('LOCALAPPDATA', '')) / 'Programs' / 'Ollama' / 'ollama.exe',
            Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'Ollama' / 'ollama.exe',
            Path.home() / 'AppData' / 'Local' / 'Programs' / 'Ollama' / 'ollama.exe',
        ]
        for c in candidates:
            if c.is_file():
                s = str(c)
                self._exe_cache = (s, now + 60.0)
                return s
        self._exe_cache = ('', now + 15.0)
        return ''

    def set_custom_exe(self, exe_path: str):
        p = _load_prefs()
        p['ollama_exe'] = str(exe_path or '').strip()
        _save_prefs(p)
        self._exe_cache = ('', 0.0)
        self.invalidate_cache()

    def api_json(self, method: str, path: str, body=None, timeout: float = 4.0):
        payload = json.dumps(body, ensure_ascii=False).encode('utf-8') if body is not None else None
        hdrs = {'Connection': 'keep-alive'}
        if payload is not None:
            hdrs['Content-Type'] = 'application/json'
        last_exc = None
        for attempt in range(2):
            conn = self._get_conn(timeout=timeout)
            try:
                conn.request(method, path, payload, hdrs)
                resp = conn.getresponse()
                raw = resp.read()
                if resp.will_close:
                    self._reset_conn()
                if resp.status == 200 and not raw:
                    return {}
                try:
                    data = json.loads(raw.decode('utf-8', errors='replace')) if raw else {}
                except ValueError as ve:
                    raise OllamaError('port_occupied', f'Cổng 11434 phản hồi không phải Ollama (HTTP {resp.status}).') from ve
                if resp.status >= 400 or (isinstance(data, dict) and data.get('error')):
                    err_txt = str((data.get('error') if isinstance(data, dict) else '') or f'HTTP {resp.status}')
                    low = err_txt.lower()
                    if 'not found' in low or 'pull' in low:
                        raise OllamaError('model_missing', f'Model chưa được cài trên Ollama: {err_txt}')
                    if any(k in low for k in ('memory', 'out of memory', 'vram', 'allocate', 'oom')):
                        raise OllamaError('oom', f'Không đủ RAM/VRAM để nạp model: {err_txt}')
                    raise OllamaError('api_error', err_txt[:260])
                return data
            except OllamaError:
                raise
            except (http.client.RemoteDisconnected, http.client.CannotSendRequest, http.client.BadStatusLine, ConnectionResetError, BrokenPipeError) as exc:
                # Stale keep-alive socket — transparently reconnect once
                self._reset_conn()
                last_exc = exc
                if attempt == 0:
                    continue
                break
            except TimeoutError as exc:
                self._reset_conn()
                raise OllamaError('timeout', 'Ollama phản hồi quá thời gian chờ.') from exc
            except (OSError, http.client.HTTPException) as exc:
                self._reset_conn()
                last_exc = exc
                break
        exe = self.find_ollama_exe()
        if not exe:
            raise OllamaError('not_installed', 'Máy tính chưa cài đặt Ollama (không tìm thấy ollama.exe).') from last_exc
        raise OllamaError('not_running', 'Dịch vụ Ollama chưa khởi động tại 127.0.0.1:11434.') from last_exc

    def check_service(self, timeout: float = 3.5, max_age_s: float = 0.0, force: bool = False) -> dict:
        """Honest live health check with optional TTL cache (version, installed models, /api/ps device)."""
        now = time.monotonic()
        if not force and max_age_s > 0.0:
            with self._svc_lock:
                cached, ts = self._svc_cache
                if cached is not None and (now - ts) <= max_age_s:
                    return dict(cached)
        exe = self.find_ollama_exe(force=force)
        try:
            ver_j = self.api_json('GET', '/api/version', timeout=timeout)
            ver = str(ver_j.get('version') or '')
            tags_j = self.api_json('GET', '/api/tags', timeout=5.0)
            installed = {}
            for it in (tags_j.get('models') or []):
                nm = str(it.get('name') or '')
                if nm:
                    installed[nm] = {
                        'size_gb': round(float(it.get('size') or 0) / (1024 ** 3), 2),
                        'modified': str(it.get('modified_at') or '')[:10],
                    }
            # Real device state from /api/ps (NEVER hardcoded!)
            device_label = 'Chưa nạp model'
            running_models = []
            try:
                ps_j = self.api_json('GET', '/api/ps', timeout=3.0)
                for rm in (ps_j.get('models') or []):
                    r_name = str(rm.get('name') or '')
                    sz = float(rm.get('size') or 0)
                    sz_vram = float(rm.get('size_vram') or 0)
                    running_models.append(r_name)
                    if sz > 0:
                        if sz_vram >= sz * 0.95:
                            device_label = 'GPU NVIDIA'
                        elif sz_vram > 0:
                            device_label = 'GPU + CPU'
                        else:
                            device_label = 'CPU'
            except Exception:
                pass
            res = {
                'running': True, 'installed_exe': bool(exe), 'exe': exe,
                'version': ver, 'models': installed, 'running_models': running_models,
                'device_label': device_label, 'error_kind': '', 'error_msg': '',
            }
        except OllamaError as oe:
            res = {
                'running': False, 'installed_exe': bool(exe), 'exe': exe,
                'version': '', 'models': {}, 'running_models': [],
                'device_label': 'Chưa kết nối', 'error_kind': oe.kind, 'error_msg': str(oe),
            }
        with self._svc_lock:
            self._svc_cache = (dict(res), time.monotonic())
        return res

    def start_service(self, timeout_s: float = 30.0) -> dict:
        """Silently start `ollama serve` on loopback 127.0.0.1:11434 (no CMD window, no duplicate procs)."""
        st = self.check_service(timeout=2.5)
        if st['running']:
            return st
        exe = self.find_ollama_exe()
        if not exe:
            raise OllamaError('not_installed', 'Máy tính chưa cài đặt Ollama. Nhấn "Cài Ollama" để tải bản chính thức.')
        with self._start_lock:
            st = self.check_service(timeout=2.0)
            if st['running']:
                return st
            env = os.environ.copy()
            env['OLLAMA_HOST'] = f'{OLLAMA_HOST}:{OLLAMA_PORT}'
            self._serve_proc = subprocess.Popen(
                [exe, 'serve'],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        deadline = time.monotonic() + max(5.0, float(timeout_s))
        wait = 0.35
        while time.monotonic() < deadline:
            time.sleep(wait)
            st = self.check_service(timeout=2.5)
            if st['running']:
                return st
            wait = min(1.2, wait * 1.25)
        raise OllamaError('not_running', 'Đã khởi chạy Ollama nhưng cổng 127.0.0.1:11434 chưa phản hồi sau 30 giây.')

    def ensure_ready(self, model_id: str, auto_start: bool = True) -> dict:
        """Ensure Ollama is running AND `model_id` is installed locally; raises typed OllamaError otherwise."""
        st = self.check_service(timeout=3.5)
        if not st['running']:
            if auto_start and st['installed_exe']:
                st = self.start_service(timeout_s=30.0)
            else:
                raise OllamaError(st['error_kind'] or 'not_running', st['error_msg'], model_id=model_id)
        if model_id not in st['models']:
            raise OllamaError(
                'model_missing',
                f'Model {model_id} chưa được tải trên máy. Mở "Quản lý model" để tải ngay trong TunVN.',
                model_id=model_id,
            )
        return st

    def pull_model(self, model_id: str, on_progress=None, cancel_ev=None):
        """Stream official POST /api/pull with real %, MB downloaded/total, speed & ETA (§03)."""
        info = next((m for m in QWEN3_CATALOG if m['id'] == model_id), None)
        need_gb = float(info['est_gb']) if info else 5.0
        free_gb = shutil.disk_usage(str(Path.home())).free / (1024 ** 3)
        if free_gb < need_gb + 1.0:
            raise OllamaError('api_error', f'Ổ đĩa chỉ còn {free_gb:.1f} GB trống, cần ít nhất {need_gb + 1.0:.1f} GB để tải {model_id}.')

        st = self.check_service(timeout=3.5)
        if not st['running']:
            if st['installed_exe']:
                st = self.start_service(timeout_s=30.0)
            else:
                raise OllamaError('not_installed', 'Cần cài đặt Ollama trước khi tải model Qwen3.')

        conn = http.client.HTTPConnection(OLLAMA_HOST, OLLAMA_PORT, timeout=600)
        try:
            body = json.dumps({'name': model_id, 'stream': True}).encode('utf-8')
            conn.request('POST', '/api/pull', body, {'Content-Type': 'application/json'})
            resp = conn.getresponse()
            if resp.status >= 400:
                raise OllamaError('api_error', f'Ollama từ chối tải {model_id} (HTTP {resp.status}).')
            t0 = time.monotonic()
            while True:
                if cancel_ev is not None and cancel_ev.is_set():
                    raise OllamaError('api_error', 'Đã hủy tải model theo yêu cầu.')
                raw_ln = resp.readline()
                if not raw_ln:
                    break
                try:
                    ev = json.loads(raw_ln.decode('utf-8', errors='replace'))
                except ValueError:
                    continue
                if ev.get('error'):
                    raise OllamaError('api_error', str(ev['error']))
                status = str(ev.get('status') or '')
                tot = int(ev.get('total') or 0)
                comp = int(ev.get('completed') or 0)
                pct = int(round(comp * 100.0 / tot)) if tot > 0 else (100 if status == 'success' else 0)
                el = max(0.1, time.monotonic() - t0)
                spd_mb = (comp / (1024 ** 2)) / el if comp > 0 else 0.0
                eta_s = int((tot - comp) / max(1.0, comp / el)) if (tot > comp > 0) else 0
                if callable(on_progress):
                    on_progress(pct, status, comp / (1024 ** 2), tot / (1024 ** 2), spd_mb, eta_s)
        finally:
            conn.close()

    def delete_model(self, model_id: str):
        self.api_json('DELETE', '/api/delete', {'name': model_id}, timeout=15.0)
        self.invalidate_cache()


OLLAMA = OllamaManager()


# ── IN-APP QWEN3 MODEL MANAGER MODAL (§03) ───────────────────────────────────
def open_ollama_model_manager(parent, ui, on_changed=None):
    """Theme-synced In-App Ollama & Qwen3 Model Manager (NO PowerShell / CMD needed!)."""
    p = ui.tm.colors
    win = tk.Toplevel(parent, bg=p['modal_bg'])
    win.title('TV | Quản lý Model Qwen3 Offline (Ollama)')
    win.transient(parent)
    win.geometry('720x520')
    win.minsize(640, 460)
    if hasattr(ui, 'brand'):
        ui.brand.apply_window_icon(win)

    hdr = tk.Frame(win, bg=p['title_bar_bg'], padx=16, pady=10)
    hdr.pack(fill='x')
    if hasattr(ui, 'brand'):
        ui.brand.make_dialog_logo_label(hdr, p['title_bar_bg'], size=22).pack(side='left')
    tk.Label(hdr, text='  |  Quản lý Model Qwen3 Offline (AI Local)', bg=p['title_bar_bg'],
             fg=p['text_primary'], font=('Segoe UI Semibold', -13)).pack(side='left')
    tk.Button(hdr, text='✕', command=win.destroy, bg=p['title_bar_bg'], fg=p['text_secondary'],
              bd=0, padx=8, cursor='hand2').pack(side='right')

    body = tk.Frame(win, bg=p['modal_bg'], padx=16, pady=12)
    body.pack(fill='both', expand=True)

    # Service status bar
    svc_box = tk.Frame(body, bg=p['secondary_panel_bg'], padx=12, pady=8,
                       highlightthickness=1, highlightbackground=p['border_secondary'])
    svc_box.pack(fill='x', pady=(0, 10))
    svc_lbl = tk.Label(svc_box, text='Đang kiểm tra dịch vụ Ollama (127.0.0.1:11434)…',
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -11), anchor='w')
    svc_lbl.pack(side='left', fill='x', expand=True)

    svc_btns = tk.Frame(svc_box, bg=p['secondary_panel_bg'])
    svc_btns.pack(side='right')

    cards_box = tk.Frame(body, bg=p['modal_bg'])
    cards_box.pack(fill='both', expand=True)

    prog_lbl = tk.Label(body, text='Sẵn sàng.', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10), anchor='w')
    prog_lbl.pack(fill='x', pady=(8, 3))
    pb = ttk.Progressbar(body, mode='determinate', maximum=100, value=0)
    pb.pack(fill='x')

    cancel_ev = threading.Event()
    pulling = [False]

    def _pick_exe():
        ep = fd.askopenfilename(parent=win, title='Chọn file ollama.exe', filetypes=[('Ollama', 'ollama.exe'), ('Executable', '*.exe')])
        if ep:
            OLLAMA.set_custom_exe(ep)
            _refresh()

    def _start_srv():
        prog_lbl.configure(text='Đang khởi động dịch vụ Ollama nền (tối đa 30s)…')
        def _w():
            try:
                OLLAMA.start_service(timeout_s=30.0)
                ui.q.put(lambda: (prog_lbl.configure(text='✓ Ollama đã khởi động thành công!'), _refresh()))
            except Exception as exc:
                ui.q.put(lambda e=str(exc): prog_lbl.configure(text=f'✖ {e}'))
        threading.Thread(target=_w, daemon=True).start()

    def _pull(mid):
        if pulling[0]:
            return
        pulling[0] = True
        cancel_ev.clear()
        pb['value'] = 0
        prog_lbl.configure(text=f'Đang kết nối tải {mid} từ Ollama…')
        def _w():
            try:
                def _cb(pct, status, mb_done, mb_tot, spd, eta):
                    txt = f'Đang tải {mid}: {pct}% ({mb_done:.0f}/{mb_tot:.0f} MB • {spd:.1f} MB/s • còn ~{eta}s)' if mb_tot > 0 else f'{mid}: {status}'
                    ui.q.put(lambda p0=pct, t0=txt: (pb.configure(value=p0), prog_lbl.configure(text=t0)) if win.winfo_exists() else None)
                OLLAMA.pull_model(mid, on_progress=_cb, cancel_ev=cancel_ev)
                ui.q.put(lambda: (pb.configure(value=100), prog_lbl.configure(text=f'✓ Đã tải hoàn tất {mid}!'), _refresh()))
            except Exception as exc:
                ui.q.put(lambda e=str(exc): prog_lbl.configure(text=f'✖ Lỗi tải {mid}: {e}') if win.winfo_exists() else None)
            finally:
                pulling[0] = False
        threading.Thread(target=_w, daemon=True).start()

    def _delete(mid):
        if not mb.askyesno('Gỡ model', f'Gỡ model {mid} khỏi Ollama?', parent=win):
            return
        def _w():
            try:
                OLLAMA.delete_model(mid)
                ui.q.put(lambda: (prog_lbl.configure(text=f'Đã gỡ {mid}.'), _refresh()))
            except Exception as exc:
                ui.q.put(lambda e=str(exc): prog_lbl.configure(text=f'✖ {e}'))
        threading.Thread(target=_w, daemon=True).start()

    def _render(st):
        if not win.winfo_exists():
            return
        for w in svc_btns.winfo_children():
            w.destroy()
        for w in cards_box.winfo_children():
            w.destroy()

        if st['running']:
            svc_lbl.configure(
                text=f"✓ Ollama v{st['version']} đang hoạt động (127.0.0.1:11434) • Thiết bị: {st['device_label']}",
                fg=p['status_ok'],
            )
            tk.Button(svc_btns, text='Làm mới', command=_refresh, bg=p['card_bg'], fg=p['text_primary'],
                      bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')
        else:
            svc_lbl.configure(text=f"⚠ {st['error_msg']}", fg=p['status_warn'])
            if st['installed_exe']:
                tk.Button(svc_btns, text='Khởi động Ollama', command=_start_srv, bg=p['accent'], fg=p['active_button_text'],
                          bd=0, padx=9, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 4))
            else:
                tk.Button(svc_btns, text='Cài Ollama', command=lambda: webbrowser.open(OLLAMA_DOWNLOAD_URL),
                          bg=p['accent'], fg=p['active_button_text'], bd=0, padx=9, pady=3, cursor='hand2',
                          font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 4))
            tk.Button(svc_btns, text='Chọn đường dẫn', command=_pick_exe, bg=p['card_bg'], fg=p['text_primary'],
                      bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 4))
            tk.Button(svc_btns, text='Kiểm tra lại', command=_refresh, bg=p['card_bg'], fg=p['text_primary'],
                      bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')

        installed = st['models']
        for item in QWEN3_CATALOG:
            mid = item['id']
            has_m = mid in installed
            card = tk.Frame(cards_box, bg=p['secondary_panel_bg'], padx=12, pady=8,
                            highlightthickness=1, highlightbackground=p['accent'] if has_m else p['border_secondary'])
            card.pack(fill='x', pady=4)
            r1 = tk.Frame(card, bg=p['secondary_panel_bg'])
            r1.pack(fill='x')
            tk.Label(r1, text=f"{item['name']}   ({mid})", bg=p['secondary_panel_bg'], fg=p['text_primary'],
                     font=('Segoe UI Semibold', -11)).pack(side='left')
            st_txt = f"✓ Sẵn sàng ({installed[mid]['size_gb']} GB)" if has_m else f"Chưa tải (~{item['est_gb']} GB)"
            tk.Label(r1, text=st_txt, bg=p['secondary_panel_bg'],
                     fg=p['status_ok'] if has_m else p['text_muted'], font=('Segoe UI Semibold', -10)).pack(side='right')
            tk.Label(card, text=item['desc'], bg=p['secondary_panel_bg'], fg=p['text_secondary'],
                     font=('Segoe UI', -9), anchor='w').pack(fill='x', pady=(2, 5))
            r2 = tk.Frame(card, bg=p['secondary_panel_bg'])
            r2.pack(fill='x')
            if has_m:
                tk.Button(r2, text='Gỡ model', command=lambda m0=mid: _delete(m0), bg=p['card_bg'], fg=p['status_err'],
                          bd=0, padx=9, pady=3, cursor='hand2', font=('Segoe UI', -9)).pack(side='right')
            else:
                tk.Button(r2, text='Tải model', command=lambda m0=mid: _pull(m0), bg=p['accent'], fg=p['active_button_text'],
                          bd=0, padx=10, pady=3, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='right')
        if callable(on_changed):
            on_changed(st)

    def _refresh():
        threading.Thread(target=lambda: ui.q.put(lambda s=OLLAMA.check_service(): _render(s)), daemon=True).start()

    win.protocol('WM_DELETE_WINDOW', lambda: (cancel_ev.set(), win.destroy()))
    win.bind('<Escape>', lambda _e: (cancel_ev.set(), win.destroy()))
    _refresh()
    return win


# ── DEDICATED LOCAL AI ERROR MODAL (§12 — ZERO CLOUD QUOTA BUTTONS!) ─────────
def show_ollama_error_modal(parent, ui, err_kind, model_id, done_cnt, total_cnt, detail_msg,
                            on_retry=None, on_switch_4b=None, on_changed=None):
    """Theme-synced Local AI error modal tailored to exact failure kind (§12)."""
    p = ui.tm.colors
    titles = {
        'not_installed': 'CHƯA CÀI ĐẶT OLLAMA',
        'not_running': 'KHÔNG THỂ KẾT NỐI OLLAMA',
        'port_occupied': 'CỔNG 11434 BỊ CHIẾM DỤNG',
        'model_missing': 'CHƯA CÀI ĐẶT MODEL',
        'oom': 'KHÔNG ĐỦ BỘ NHỚ RAM / VRAM',
        'timeout': 'OLLAMA PHẢN HỒI CHẬM',
    }
    title = titles.get(err_kind, 'LỖI DỊCH QWEN3 OFFLINE')

    win = tk.Toplevel(parent, bg=p['modal_bg'])
    win.title(f'TV | {title}')
    win.transient(parent)
    win.grab_set()
    win.geometry('520x270')
    if hasattr(ui, 'brand'):
        ui.brand.apply_window_icon(win)

    fr = tk.Frame(win, bg=p['modal_bg'], padx=18, pady=16)
    fr.pack(fill='both', expand=True)
    tk.Label(fr, text=title, bg=p['modal_bg'], fg=p['status_warn'], font=('Segoe UI Bold', -13), anchor='w').pack(fill='x', pady=(0, 6))
    info = f'Model: {model_id}   •   Địa chỉ: 127.0.0.1:11434\nĐã dịch: {done_cnt}/{total_cnt} câu   •   Còn lại: {max(0, total_cnt - done_cnt)} câu'
    tk.Label(fr, text=info, bg=p['modal_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -11), justify='left', anchor='w').pack(fill='x', pady=(0, 8))
    tk.Label(fr, text=str(detail_msg or '')[:260], bg=p['secondary_panel_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -10), justify='left', anchor='w', wraplength=475, padx=10, pady=8).pack(fill='x', pady=(0, 14))

    bar = tk.Frame(fr, bg=p['modal_bg'])
    bar.pack(fill='x', side='bottom')

    tk.Button(bar, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=12, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='right')

    if err_kind == 'not_installed':
        tk.Button(bar, text='Cài Ollama', command=lambda: webbrowser.open(OLLAMA_DOWNLOAD_URL),
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='right', padx=(0, 8))
        tk.Button(bar, text='Quản lý model', command=lambda: (win.destroy(), open_ollama_model_manager(parent, ui, on_changed)),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')
    elif err_kind == 'not_running':
        def _do_start():
            win.destroy()
            def _w():
                try:
                    OLLAMA.start_service(timeout_s=30.0)
                    if callable(on_retry):
                        ui.q.put(on_retry)
                except Exception as exc:
                    ui.q.put(lambda e=str(exc): mb.showwarning('Ollama', e, parent=parent))
            threading.Thread(target=_w, daemon=True).start()
        tk.Button(bar, text='Khởi động Ollama', command=_do_start, bg=p['accent'], fg=p['active_button_text'],
                  bd=0, padx=14, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right', padx=(0, 8))
        tk.Button(bar, text='Quản lý model', command=lambda: (win.destroy(), open_ollama_model_manager(parent, ui, on_changed)),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')
    elif err_kind == 'model_missing':
        tk.Button(bar, text=f'Tải {model_id}', command=lambda: (win.destroy(), open_ollama_model_manager(parent, ui, on_changed)),
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='right', padx=(0, 8))
    elif err_kind == 'oom':
        if callable(on_switch_4b):
            tk.Button(bar, text='Chọn Qwen3 4B', command=lambda: (win.destroy(), on_switch_4b()),
                      bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=6, cursor='hand2',
                      font=('Segoe UI Semibold', -10)).pack(side='right', padx=(0, 8))
    if callable(on_retry) and err_kind not in ('not_installed', 'model_missing'):
        tk.Button(bar, text='Thử lại', command=lambda: (win.destroy(), on_retry()),
                  bg=p['card_bg'], fg=p['accent'], bd=0, padx=12, pady=6, cursor='hand2',
                  font=('Segoe UI Semibold', -10)).pack(side='left')
    win.bind('<Escape>', lambda _e: win.destroy())
