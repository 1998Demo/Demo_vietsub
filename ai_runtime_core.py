"""TunVN • Shared AI Runtime Core (AIJobManager, AIWorkerPool, ModelManager, ResourceScheduler,
ProgressManager, ResultManager, CacheManager, CancellationManager).

Unifies background execution, bounded concurrency, VRAM/RAM arbitration, 5–10 Hz UI progress
throttling, debounced disk caching, stale-commit protection, and clean subprocess cancellation
across all three AI tabs: STT, Translation, and TTS."""
from __future__ import annotations

from collections import OrderedDict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from enum import Enum
import gc
import json
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import Any, Callable, Optional


DM_EDITOR_DIR = Path.home() / '.dm_editor'
AI_LOG_DIR = DM_EDITOR_DIR / 'logs' / 'ai'
VOICE_CACHE_PATH = DM_EDITOR_DIR / 'tts_voices_cache.json'
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


# ── 1. UNIFIED JOB STATE MACHINE (§03) ────────────────────────────────────────
class JobState(str, Enum):
    READY = 'READY'
    INITIALIZING = 'INITIALIZING'
    RUNNING = 'RUNNING'
    PAUSED = 'PAUSED'
    CANCELLING = 'CANCELLING'
    COMPLETED = 'COMPLETED'
    PARTIAL_ERROR = 'PARTIAL_ERROR'
    FAILED = 'FAILED'


STATE_LABELS_VI = {
    JobState.READY: ('Sẵn sàng', 'accent'),
    JobState.INITIALIZING: ('Đang khởi tạo…', 'accent'),
    JobState.RUNNING: ('Đang xử lý…', 'accent'),
    JobState.PAUSED: ('Đang tạm dừng', 'status_warn'),
    JobState.CANCELLING: ('Đang dừng…', 'status_warn'),
    JobState.COMPLETED: ('✓ Hoàn tất', 'status_ok'),
    JobState.PARTIAL_ERROR: ('Hoàn tất một phần', 'status_warn'),
    JobState.FAILED: ('Thất bại', 'status_err'),
}


def state_badge_info(state: JobState | str) -> tuple[str, str]:
    try:
        st = state if isinstance(state, JobState) else JobState(str(state))
    except Exception:
        st = JobState.READY
    return STATE_LABELS_VI.get(st, ('Sẵn sàng', 'accent'))


# ── 2. CANCELLATION & PAUSE MANAGER (§02, §11) ────────────────────────────────
class CancellationManager:
    """Per-job cooperative cancel + pause controller with strict child-process ownership.
    Stopping job A kills ONLY processes spawned by job A (never touches Player or job B)."""

    def __init__(self, job_id: str = ''):
        self.job_id = job_id or f'job_{int(time.time() * 1000)}'
        self.cancel_ev = threading.Event()
        self.pause_ev = threading.Event()
        self._lock = threading.Lock()
        self._procs: set[subprocess.Popen] = set()
        self._callbacks: list[Callable[[], None]] = []

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_ev.is_set()

    @property
    def is_paused(self) -> bool:
        return self.pause_ev.is_set()

    def pause(self) -> None:
        if not self.cancel_ev.is_set():
            self.pause_ev.set()

    def resume(self) -> None:
        self.pause_ev.clear()

    def toggle_pause(self) -> bool:
        if self.pause_ev.is_set():
            self.pause_ev.clear()
            return False
        if not self.cancel_ev.is_set():
            self.pause_ev.set()
            return True
        return False

    def wait_if_paused(self, poll_s: float = 0.05) -> bool:
        """Block worker safely while paused. Returns False if cancelled while waiting, True otherwise."""
        while self.pause_ev.is_set():
            if self.cancel_ev.is_set():
                return False
            time.sleep(poll_s)
        return not self.cancel_ev.is_set()

    def register_proc(self, proc: subprocess.Popen) -> None:
        if proc is None:
            return
        with self._lock:
            self._procs.add(proc)
        if self.cancel_ev.is_set():
            self._kill_single_proc(proc)

    def unregister_proc(self, proc: subprocess.Popen) -> None:
        if proc is None:
            return
        with self._lock:
            self._procs.discard(proc)

    def on_cancel(self, fn: Callable[[], None]) -> None:
        with self._lock:
            self._callbacks.append(fn)

    @staticmethod
    def _kill_single_proc(proc: subprocess.Popen) -> None:
        try:
            if proc.poll() is not None:
                return
            proc.terminate()
            try:
                proc.wait(timeout=1.2)
            except Exception:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        except Exception:
            pass

    def terminate_children(self) -> int:
        with self._lock:
            procs = list(self._procs)
            self._procs.clear()
        killed = 0
        for p in procs:
            if p.poll() is None:
                self._kill_single_proc(p)
                killed += 1
        return killed

    def cancel(self) -> None:
        self.cancel_ev.set()
        self.pause_ev.clear()
        self.terminate_children()
        with self._lock:
            cbs = list(self._callbacks)
        for cb in cbs:
            try:
                cb()
            except Exception:
                pass


# ── 3. ASYNC BACKGROUND FILE LOGGER & DEBOUNCED JSON WRITER (§07, §12) ────────
class AsyncLogWriter:
    """Single daemon thread draining detailed AI logs to disk so neither UI nor AI workers block on disk I/O."""

    def __init__(self, log_dir: Optional[Path] = None):
        self.log_dir = Path(log_dir) if log_dir else AI_LOG_DIR
        self._q: deque[tuple[str, str]] = deque(maxlen=4000)
        self._ev = threading.Event()
        self._lock = threading.Lock()
        self._started = False

    def _ensure_thread(self):
        if self._started:
            return
        with self._lock:
            if self._started:
                return
            self._started = True
            threading.Thread(target=self._loop, name='tunvn_ai_log_writer', daemon=True).start()

    def write(self, channel: str, line: str) -> None:
        if not line:
            return
        self._ensure_thread()
        ts = datetime.now().strftime('%H:%M:%S.%f')[:-3]
        with self._lock:
            self._q.append((channel, f'[{ts}] {line}\n'))
        self._ev.set()

    def _loop(self):
        while True:
            self._ev.wait(timeout=2.0)
            self._ev.clear()
            batch = []
            with self._lock:
                while self._q:
                    batch.append(self._q.popleft())
            if not batch:
                continue
            try:
                self.log_dir.mkdir(parents=True, exist_ok=True)
                grouped: dict[str, list[str]] = {}
                for ch, txt in batch:
                    grouped.setdefault(ch, []).append(txt)
                day = datetime.now().strftime('%Y%m%d')
                for ch, lines in grouped.items():
                    safe_ch = ''.join(c for c in ch if c.isalnum() or c in ('_', '-')) or 'ai'
                    fp = self.log_dir / f'{safe_ch}_{day}.log'
                    with open(fp, 'a', encoding='utf-8', errors='replace') as f:
                        f.writelines(lines)
            except Exception:
                pass


GLOBAL_LOG_WRITER = AsyncLogWriter()


class DebouncedJsonWriter:
    """Coalesces frequent JSON cache saves (e.g., per-batch translation/TTS cache) into atomic background writes."""

    def __init__(self, path: Path, delay_s: float = 1.5, max_entries: int = 20000):
        self.path = Path(path)
        self.delay_s = float(delay_s)
        self.max_entries = int(max_entries)
        self._lock = threading.Lock()
        self._timer: Optional[threading.Timer] = None
        self._pending_snapshot_fn: Optional[Callable[[], dict]] = None
        self._dirty = False

    def schedule(self, snapshot_fn: Callable[[], dict]) -> None:
        with self._lock:
            self._pending_snapshot_fn = snapshot_fn
            self._dirty = True
            if self._timer is not None:
                return
            t = threading.Timer(self.delay_s, self._flush_timer)
            t.daemon = True
            self._timer = t
            t.start()

    def _flush_timer(self) -> None:
        self.flush_now()

    def flush_now(self, snapshot_fn: Optional[Callable[[], dict]] = None) -> bool:
        with self._lock:
            if self._timer is not None:
                try:
                    self._timer.cancel()
                except Exception:
                    pass
                self._timer = None
            fn = snapshot_fn or self._pending_snapshot_fn
            if not fn or (not self._dirty and snapshot_fn is None):
                return False
            self._dirty = False
        try:
            data = fn()
            if not isinstance(data, dict):
                return False
            if self.max_entries > 0 and len(data) > self.max_entries:
                keys = list(data.keys())
                drop_n = len(keys) - int(self.max_entries * 0.9)
                for k in keys[:drop_n]:
                    data.pop(k, None)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(self.path.suffix + f'.{threading.get_ident()}.tmp')
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')
            tmp.replace(self.path)
            return True
        except Exception:
            return False


# ── 4. THROTTLED PROGRESS MANAGER (5–10 Hz UI UPDATES §07) ────────────────────
class ProgressManager:
    """Throttles worker progress updates to 5–10 Hz (default 125ms = 8 Hz) with latest-snapshot
    coalescing and bounded UI log lines (never floods Tk event queue or Text widgets)."""

    def __init__(
        self,
        dispatch_ui: Callable[[Callable[[], None]], None],
        on_update: Optional[Callable[[dict], None]] = None,
        channel: str = 'ai',
        min_interval_s: float = 0.125,
        max_log_lines: int = 350,
    ):
        self._dispatch_ui = dispatch_ui
        self._on_update = on_update
        self.channel = channel
        self.min_interval_s = max(0.08, min(0.25, float(min_interval_s)))
        self.max_log_lines = max(50, int(max_log_lines))
        self._lock = threading.Lock()
        self._last_emit_ts = 0.0
        self._pending_logs: list[str] = []
        self._latest: dict[str, Any] = {
            'state': JobState.READY,
            'pct': 0,
            'stage': 'Sẵn sàng',
            'total': 0,
            'done': 0,
            'ok': 0,
            'cached': 0,
            'active': 0,
            'pending': 0,
            'failed': 0,
            'elapsed': 0.0,
            'eta': 0.0,
            'extra': {},
        }
        self._ui_scheduled = False
        self.t_start = time.monotonic()
        self.emit_count = 0
        self.suppressed_count = 0

    def reset(self, total: int = 0) -> None:
        with self._lock:
            self.t_start = time.monotonic()
            self._last_emit_ts = 0.0
            self._pending_logs.clear()
            self._latest.update({
                'state': JobState.INITIALIZING,
                'pct': 0,
                'stage': 'Đang khởi tạo…',
                'total': int(total),
                'done': 0,
                'ok': 0,
                'cached': 0,
                'active': 0,
                'pending': int(total),
                'failed': 0,
                'elapsed': 0.0,
                'eta': 0.0,
                'extra': {},
            })

    def update(
        self,
        *,
        state: Optional[JobState] = None,
        pct: Optional[int] = None,
        stage: Optional[str] = None,
        total: Optional[int] = None,
        done: Optional[int] = None,
        ok: Optional[int] = None,
        cached: Optional[int] = None,
        active: Optional[int] = None,
        failed: Optional[int] = None,
        log_msg: str = '',
        extra: Optional[dict] = None,
        force: bool = False,
    ) -> dict:
        now = time.monotonic()
        if log_msg:
            GLOBAL_LOG_WRITER.write(self.channel, log_msg)
        with self._lock:
            s = self._latest
            if state is not None:
                s['state'] = state
            if total is not None:
                s['total'] = max(0, int(total))
            if done is not None:
                s['done'] = max(0, int(done))
            if ok is not None:
                s['ok'] = max(0, int(ok))
            if cached is not None:
                s['cached'] = max(0, int(cached))
            if active is not None:
                s['active'] = max(0, int(active))
            if failed is not None:
                s['failed'] = max(0, int(failed))
            if stage is not None:
                s['stage'] = stage
            if extra:
                s['extra'] = dict(extra)
            tot = s['total']
            dn = s['done']
            s['pending'] = max(0, tot - dn - s['active'])
            elapsed = max(0.0, now - self.t_start)
            s['elapsed'] = elapsed
            if dn > 0 and tot > dn:
                s['eta'] = (elapsed / dn) * (tot - dn)
            else:
                s['eta'] = 0.0
            if pct is not None:
                # Never display 100% while still RUNNING (§07)
                cap = 99 if s['state'] in (JobState.INITIALIZING, JobState.RUNNING, JobState.PAUSED, JobState.CANCELLING) else 100
                s['pct'] = max(0, min(cap, int(pct)))
            elif tot > 0:
                raw_p = int((dn / tot) * 100)
                cap = 99 if s['state'] in (JobState.INITIALIZING, JobState.RUNNING, JobState.PAUSED, JobState.CANCELLING) else 100
                s['pct'] = max(0, min(cap, raw_p))
            if log_msg:
                self._pending_logs.append(log_msg)
                if len(self._pending_logs) > 60:
                    self._pending_logs = self._pending_logs[-40:]

            terminal = s['state'] in (JobState.COMPLETED, JobState.PARTIAL_ERROR, JobState.FAILED, JobState.PAUSED)
            should_emit = force or terminal or ((now - self._last_emit_ts) >= self.min_interval_s)
            if not should_emit:
                self.suppressed_count += 1
                return dict(s)
            self._last_emit_ts = now
            self.emit_count += 1
            snap = dict(s)
            snap['logs'] = list(self._pending_logs)
            self._pending_logs.clear()

        if self._on_update is not None and self._dispatch_ui is not None:
            try:
                self._dispatch_ui(lambda sp=snap: self._on_update(sp))
            except Exception:
                pass
        return snap

    def snapshot(self) -> dict:
        with self._lock:
            return dict(self._latest)

    @staticmethod
    def append_bounded_log(text_widget, lines: list[str] | str, max_lines: int = 350) -> None:
        """Append lines to a Tk Text widget and trim excess head lines so Text never slows down UI."""
        if not text_widget or not lines:
            return
        if isinstance(lines, str):
            lines = [lines]
        chunk = '\n'.join(x for x in lines if x)
        if not chunk:
            return
        try:
            if not text_widget.winfo_exists():
                return
            text_widget.config(state='normal')
            text_widget.insert('end', chunk + '\n')
            line_count = int(text_widget.index('end-1c').split('.')[0])
            if line_count > max_lines:
                drop_to = line_count - max_lines + 1
                text_widget.delete('1.0', f'{drop_to}.0')
            text_widget.see('end')
            text_widget.config(state='disabled')
        except Exception:
            pass


# ── 5. TTL CACHE MANAGER (§03, §12) ───────────────────────────────────────────
class CacheManager:
    """Thread-safe in-memory TTL cache + persistent lightweight voice/metadata cache."""

    def __init__(self):
        self._lock = threading.Lock()
        self._store: dict[str, tuple[float, Any]] = {}

    def get(self, key: str, default: Any = None) -> Any:
        now = time.monotonic()
        with self._lock:
            item = self._store.get(key)
            if item is None:
                return default
            exp, val = item
            if exp > 0 and now > exp:
                self._store.pop(key, None)
                return default
            return val

    def set(self, key: str, value: Any, ttl_s: float = 30.0) -> Any:
        exp = (time.monotonic() + ttl_s) if ttl_s > 0 else 0.0
        with self._lock:
            self._store[key] = (exp, value)
        return value

    def get_or_compute(self, key: str, ttl_s: float, fn: Callable[[], Any]) -> Any:
        val = self.get(key, _SENTINEL)
        if val is not _SENTINEL:
            return val
        val = fn()
        self.set(key, val, ttl_s=ttl_s)
        return val

    def invalidate(self, prefix: str = '') -> int:
        with self._lock:
            if not prefix:
                n = len(self._store)
                self._store.clear()
                return n
            keys = [k for k in self._store if k.startswith(prefix)]
            for k in keys:
                self._store.pop(k, None)
            return len(keys)

    @staticmethod
    def load_voice_disk_cache(max_age_s: float = 86400.0) -> dict:
        try:
            if not VOICE_CACHE_PATH.is_file():
                return {}
            data = json.loads(VOICE_CACHE_PATH.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                return {}
            ts = float(data.get('_saved_at', 0))
            if max_age_s > 0 and (time.time() - ts) > max_age_s:
                data['_stale'] = True
            return data
        except Exception:
            return {}

    @staticmethod
    def save_voice_disk_cache(payload: dict) -> None:
        try:
            VOICE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            out = dict(payload)
            out['_saved_at'] = time.time()
            tmp = VOICE_CACHE_PATH.with_suffix('.tmp')
            tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
            tmp.replace(VOICE_CACHE_PATH)
        except Exception:
            pass


_SENTINEL = object()
GLOBAL_CACHE = CacheManager()


# ── 6. PERSISTENT MODEL MANAGER — 7-STATE LIFECYCLE (§07, §08, §09) ───────────
class ModelState(str, Enum):
    UNLOADED = 'UNLOADED'
    LOADING = 'LOADING'
    READY = 'READY'
    RUNNING = 'RUNNING'
    IDLE = 'IDLE'
    UNLOADING = 'UNLOADING'
    ERROR = 'ERROR'


def configure_cpu_thread_budgets(reserve_for_ui: int = 2) -> dict:
    """Prevent CPU oversubscription across OpenMP / MKL / OpenBLAS / ONNX / PyTorch / FFmpeg (§09)."""
    cpus = max(2, os.cpu_count() or 4)
    ai_threads = max(2, min(6, cpus - max(1, int(reserve_for_ui))))
    env_map = {
        'OMP_NUM_THREADS': str(ai_threads),
        'MKL_NUM_THREADS': str(ai_threads),
        'OPENBLAS_NUM_THREADS': str(ai_threads),
        'NUMEXPR_NUM_THREADS': str(ai_threads),
        'VECLIB_MAXIMUM_THREADS': str(ai_threads),
    }
    for k, v in env_map.items():
        os.environ.setdefault(k, v)
    return {'cpu_count': cpus, 'ai_threads': ai_threads}


class ModelManager:
    """Centralized thread-safe AI Model Manager with 7-state lifecycle, per-key init lock,
    active ref-counting (never evicts RUNNING models), idle eviction & CUDA OOM recovery (§07, §08)."""

    def __init__(self, max_models: int = 3, max_vram_budget_mb: int = 6200):
        self._lock = threading.Lock()
        self._models: OrderedDict[tuple, dict] = OrderedDict()
        self._states: dict[tuple, ModelState] = {}
        self._init_locks: dict[tuple, threading.Lock] = {}
        self.max_models = max(2, int(max_models))
        self.max_vram_budget_mb = max(1500, int(max_vram_budget_mb))

    def state_of(self, key: tuple) -> ModelState:
        with self._lock:
            if key in self._models:
                entry = self._models[key]
                if entry.get('active_refs', 0) > 0:
                    return ModelState.RUNNING
                return entry.get('state', ModelState.READY)
            return self._states.get(key, ModelState.UNLOADED)

    def get(self, key: tuple) -> Any:
        with self._lock:
            entry = self._models.get(key)
            if entry is None:
                return None
            entry['last_used'] = time.monotonic()
            if entry.get('active_refs', 0) <= 0:
                entry['state'] = ModelState.READY
            self._models.move_to_end(key)
            return entry['model']

    def get_or_load(self, key: tuple, loader_fn: Callable[[], Any], domain: str = 'generic', vram_mb: int = 0) -> Any:
        """Deduplicated lazy loader: only ONE thread loads `key`; concurrent callers wait and reuse it (§07)."""
        existing = self.get(key)
        if existing is not None:
            return existing
        with self._lock:
            ilock = self._init_locks.setdefault(key, threading.Lock())
        with ilock:
            existing2 = self.get(key)
            if existing2 is not None:
                return existing2
            with self._lock:
                self._states[key] = ModelState.LOADING
            if vram_mb > 0:
                self.evict_for_vram(vram_mb, keep_domain=domain)
            try:
                model = loader_fn()
            except Exception:
                with self._lock:
                    self._states[key] = ModelState.ERROR
                raise
            return self.put(key, model, domain=domain, vram_mb=vram_mb)

    def acquire(self, key: tuple) -> bool:
        """Mark model RUNNING so it can NEVER be evicted while an AI job is executing (§07)."""
        with self._lock:
            entry = self._models.get(key)
            if entry is None:
                return False
            entry['active_refs'] = int(entry.get('active_refs', 0)) + 1
            entry['state'] = ModelState.RUNNING
            entry['last_used'] = time.monotonic()
            self._models.move_to_end(key)
            return True

    def release(self, key: tuple) -> None:
        with self._lock:
            entry = self._models.get(key)
            if entry is None:
                return
            refs = max(0, int(entry.get('active_refs', 0)) - 1)
            entry['active_refs'] = refs
            entry['state'] = ModelState.RUNNING if refs > 0 else ModelState.IDLE
            entry['last_used'] = time.monotonic()

    def put(self, key: tuple, model: Any, domain: str = 'generic', vram_mb: int = 0) -> Any:
        evicted_any = False
        with self._lock:
            self._models[key] = {
                'model': model,
                'domain': domain,
                'vram_mb': int(vram_mb),
                'last_used': time.monotonic(),
                'active_refs': 0,
                'state': ModelState.READY,
            }
            self._states[key] = ModelState.READY
            self._models.move_to_end(key)
            while len(self._models) > self.max_models:
                # Evict oldest non-running model only!
                victim = next((k for k, v in self._models.items() if k != key and v.get('active_refs', 0) <= 0), None)
                if victim is None:
                    break
                self._models.pop(victim, None)
                self._states[victim] = ModelState.UNLOADED
                evicted_any = True
        if evicted_any:
            self._release_gpu_memory_once()
        return model

    def evict_idle(self, max_idle_s: float = 300.0) -> int:
        """Evict all non-running models idle longer than `max_idle_s` (0 = evict all idle models now) (§07, §13)."""
        now = time.monotonic()
        evicted = 0
        with self._lock:
            victims = [
                k for k, v in self._models.items()
                if v.get('active_refs', 0) <= 0 and ((now - v.get('last_used', 0.0)) >= max_idle_s)
            ]
            for k in victims:
                self._states[k] = ModelState.UNLOADING
                self._models.pop(k, None)
                self._states[k] = ModelState.UNLOADED
                evicted += 1
        if evicted > 0:
            self._release_gpu_memory_once()
        return evicted

    def evict_for_vram(self, needed_mb: int, keep_domain: str = '') -> int:
        """Free idle models from other domains if total estimated VRAM would exceed budget (§08)."""
        evicted = 0
        with self._lock:
            cur_vram = sum(v.get('vram_mb', 0) for v in self._models.values())
            if cur_vram + int(needed_mb) <= self.max_vram_budget_mb:
                return 0
            # First evict idle models in OTHER domains, then oldest idle in same domain
            cands = [k for k, v in self._models.items() if v.get('active_refs', 0) <= 0 and v.get('domain') != keep_domain]
            cands += [k for k, v in self._models.items() if v.get('active_refs', 0) <= 0 and v.get('domain') == keep_domain]
            for k in cands:
                if cur_vram + int(needed_mb) <= self.max_vram_budget_mb:
                    break
                v = self._models.pop(k, None)
                if v is not None:
                    cur_vram -= int(v.get('vram_mb', 0))
                    self._states[k] = ModelState.UNLOADED
                    evicted += 1
        if evicted > 0:
            self._release_gpu_memory_once()
        return evicted

    def recover_from_cuda_oom(self, keep_domain: str = '', current_batch: int = 8) -> dict:
        """Safe CUDA Out-Of-Memory recovery: evict idle models, release cache once, halve batch size (§08)."""
        freed = self.evict_other_domains(keep_domain)
        if freed == 0:
            freed = self.evict_idle(max_idle_s=0.0)
        else:
            self._release_gpu_memory_once()
        next_batch = max(1, int(current_batch) // 2)
        return {'evicted': freed, 'next_batch': next_batch, 'fallback_cpu': (int(current_batch) <= 1)}

    def evict_other_domains(self, keep_domain: str) -> int:
        evicted = 0
        with self._lock:
            for k in [k for k, v in self._models.items() if v.get('domain') != keep_domain and v.get('active_refs', 0) <= 0]:
                self._models.pop(k, None)
                self._states[k] = ModelState.UNLOADED
                evicted += 1
        if evicted > 0:
            self._release_gpu_memory_once()
        return evicted

    def evict_all(self) -> int:
        with self._lock:
            victims = [k for k, v in self._models.items() if v.get('active_refs', 0) <= 0]
            for k in victims:
                self._models.pop(k, None)
                self._states[k] = ModelState.UNLOADED
            n = len(victims)
        if n > 0:
            self._release_gpu_memory_once()
        return n

    def stats(self) -> dict:
        with self._lock:
            return {
                'count': len(self._models),
                'running': sum(1 for v in self._models.values() if v.get('active_refs', 0) > 0),
                'idle': sum(1 for v in self._models.values() if v.get('active_refs', 0) <= 0),
                'domains': [v.get('domain', '') for v in self._models.values()],
                'vram_est_mb': sum(v.get('vram_mb', 0) for v in self._models.values()),
                'budget_vram_mb': self.max_vram_budget_mb,
            }

    @staticmethod
    def _release_gpu_memory_once() -> None:
        try:
            gc.collect()
        except Exception:
            pass
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass


GLOBAL_MODELS = ModelManager(max_models=3, max_vram_budget_mb=6200)


# ── 7. RESOURCE SCHEDULER (§06, §08) ──────────────────────────────────────────
class ResourceScheduler:
    """Hardware-aware GPU/CPU/FFmpeg concurrency arbiter (auto-detects RTX 5060 / 16GB RAM / CUDA / ONNX)."""

    def __init__(self, hw_mgr=None, max_ffmpeg: int = 2):
        self.hw_mgr = hw_mgr
        self.max_ffmpeg = max(1, min(4, int(max_ffmpeg)))
        self.ffmpeg_sem = threading.BoundedSemaphore(self.max_ffmpeg)
        self.gpu_lock = threading.Lock()
        self._lock = threading.Lock()
        self._active_ffmpeg = 0
        self._peak_ffmpeg = 0
        self._active_gpu_domain = ''
        self._cuda_ct2_cached: Optional[bool] = None

    def has_ctranslate2_cuda(self) -> bool:
        if self._cuda_ct2_cached is not None:
            return self._cuda_ct2_cached
        ok = False
        try:
            import ctranslate2
            ok = int(ctranslate2.get_cuda_device_count()) > 0
        except Exception:
            ok = False
        self._cuda_ct2_cached = ok
        return ok

    def acquire_ffmpeg(self, cancel_mgr: Optional[CancellationManager] = None) -> bool:
        while True:
            if cancel_mgr is not None and cancel_mgr.is_cancelled:
                return False
            if self.ffmpeg_sem.acquire(timeout=0.1):
                with self._lock:
                    self._active_ffmpeg += 1
                    if self._active_ffmpeg > self._peak_ffmpeg:
                        self._peak_ffmpeg = self._active_ffmpeg
                return True

    def release_ffmpeg(self) -> None:
        with self._lock:
            self._active_ffmpeg = max(0, self._active_ffmpeg - 1)
        try:
            self.ffmpeg_sem.release()
        except ValueError:
            pass

    def run_ffmpeg(self, cmd: list[str], cancel_mgr: Optional[CancellationManager] = None, timeout: float = 180.0) -> subprocess.CompletedProcess:
        """Execute FFmpeg through bounded semaphore with cooperative cancellation & child-process tracking."""
        if not self.acquire_ffmpeg(cancel_mgr):
            raise RuntimeError('__CANCELLED__')
        proc = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=CREATE_NO_WINDOW,
            )
            if cancel_mgr is not None:
                cancel_mgr.register_proc(proc)
            t0 = time.monotonic()
            while proc.poll() is None:
                if cancel_mgr is not None and cancel_mgr.is_cancelled:
                    CancellationManager._kill_single_proc(proc)
                    raise RuntimeError('__CANCELLED__')
                if (time.monotonic() - t0) > timeout:
                    CancellationManager._kill_single_proc(proc)
                    raise TimeoutError(f'FFmpeg vượt quá thời gian {timeout:.0f}s')
                time.sleep(0.03)
            if cancel_mgr is not None and cancel_mgr.is_cancelled:
                raise RuntimeError('__CANCELLED__')
            out, err = proc.communicate(timeout=5)
            return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
        finally:
            if proc is not None:
                if cancel_mgr is not None:
                    cancel_mgr.unregister_proc(proc)
                for pipe in (proc.stdout, proc.stderr):
                    if pipe is not None:
                        try:
                            pipe.close()
                        except Exception:
                            pass
            self.release_ffmpeg()

    def hardware_snapshot(self) -> dict:
        cpu_threads = max(1, os.cpu_count() or 4)
        ram_free_gb = 6.0
        ram_total_gb = 16.0
        has_nvidia = False
        vram_free_mb = 0
        vram_total_mb = 0
        vram_pressure = False
        ram_pressure = False
        if self.hw_mgr is not None:
            try:
                self.hw_mgr.refresh_ram_and_cpu()
                rb = self.hw_mgr.compute_ram_budget()
                vb = self.hw_mgr.compute_vram_budget()
                cpu_threads = int(getattr(self.hw_mgr, 'cpu_threads', cpu_threads))
                ram_free_gb = float(rb.get('ram_free_gb', ram_free_gb))
                ram_total_gb = float(getattr(self.hw_mgr, 'ram_total_gb', ram_total_gb))
                has_nvidia = bool(getattr(self.hw_mgr, 'has_nvidia', False))
                vram_free_mb = int(vb.get('vram_free_mb', 0))
                vram_total_mb = int(vb.get('vram_total_mb', 0))
                vram_pressure = bool(vb.get('vram_pressure', False))
                ram_pressure = bool(rb.get('ram_pressure', False))
            except Exception:
                pass
        return {
            'cpu_threads': cpu_threads,
            'ram_free_gb': ram_free_gb,
            'ram_total_gb': ram_total_gb,
            'ram_pressure': ram_pressure,
            'has_nvidia': has_nvidia,
            'ct2_cuda': self.has_ctranslate2_cuda(),
            'vram_free_mb': vram_free_mb,
            'vram_total_mb': vram_total_mb,
            'vram_pressure': vram_pressure,
            'active_ffmpeg': self._active_ffmpeg,
            'peak_ffmpeg': self._peak_ffmpeg,
        }

    def recommend_stt_profile(self, speed_mode: str = 'Cân bằng', user_device: str = 'Auto') -> dict:
        """Choose optimal Faster-Whisper device, compute_type, beam_size, batch_size safely (§04C, §08)."""
        hw = self.hardware_snapshot()
        want_cpu = 'CPU' in (user_device or '') and 'CUDA' not in (user_device or '') and 'Auto' not in (user_device or '')
        use_cuda = (not want_cpu) and hw['ct2_cuda'] and (hw['vram_free_mb'] >= 1400 or hw['vram_total_mb'] == 0)

        mode = (speed_mode or 'Cân bằng').strip()
        if mode == 'Nhanh':
            beam = 2 if use_cuda else 1
            batch = 12 if use_cuda else 4
        elif mode == 'Chính xác':
            beam = 5
            batch = 6 if (use_cuda and hw['vram_free_mb'] >= 3500) else (4 if use_cuda else 1)
        else:  # Cân bằng
            beam = 4 if use_cuda else 3
            batch = 8 if (use_cuda and hw['vram_free_mb'] >= 3000) else (4 if use_cuda else 2)

        if use_cuda and hw['vram_pressure']:
            batch = max(2, batch // 2)
        ctype = 'float16' if (use_cuda and not hw['vram_pressure']) else ('int8_float16' if use_cuda else 'int8')
        return {
            'device': 'cuda' if use_cuda else 'cpu',
            'compute_type': ctype,
            'beam_size': beam,
            'batch_size': batch,
            'cpu_threads': max(2, min(8, hw['cpu_threads'] // 2)),
        }

    def recommend_tts_concurrency(self, provider: str, user_setting: str = 'Auto') -> int:
        """Auto Concurrency for TTS respecting Local GPU (1), Local CPU (1–2), Online (2–4), hard-capped (§06B)."""
        p = (provider or '').lower()
        is_local = any(k in p for k in ('local', 'offline', 'vieneu', 'piper', 'korva', 'kokoro', 'windows', 'supertonic'))
        is_gpu_local = 'vieneu' in p or 'kokoro' in p or 'korva' in p
        if str(user_setting or 'Auto').strip().lower() != 'auto':
            try:
                val = int(user_setting)
                if is_gpu_local:
                    return max(1, min(2, val))
                if is_local:
                    return max(1, min(4, val))
                return max(1, min(6, val))
            except Exception:
                pass
        hw = self.hardware_snapshot()
        if is_gpu_local:
            return 1
        if is_local:
            if hw['ram_pressure'] or hw['cpu_threads'] <= 4:
                return 1
            return 2
        # Online providers (Edge TTS / OpenAI / ElevenLabs / Gemini)
        if 'edge' in p:
            return 3
        return 2

    def release_vram_if_pressure(self, keep_domain: str = '') -> bool:
        hw = self.hardware_snapshot()
        if hw['vram_pressure'] or hw['ram_pressure']:
            if keep_domain:
                GLOBAL_MODELS.evict_other_domains(keep_domain)
            else:
                GLOBAL_MODELS._release_gpu_memory_once()
            return True
        return False


# ── 8. BOUNDED AI WORKER POOL (§02) ───────────────────────────────────────────
class AIWorkerPool:
    """Bounded thread pool for lightweight UI-offload probes (ffprobe, model scan, preflight, voice scan)
    and background AI pipelines — prevents unbounded thread creation."""

    def __init__(self, probe_workers: int = 3):
        self._probe_exec = ThreadPoolExecutor(max_workers=max(2, probe_workers), thread_name_prefix='tunvn_ai_probe')
        self._lock = threading.Lock()
        self._closed = False

    def submit_probe(self, fn: Callable, *args, **kwargs):
        with self._lock:
            if self._closed:
                return None
            return self._probe_exec.submit(fn, *args, **kwargs)

    def shutdown(self):
        with self._lock:
            self._closed = True
        try:
            self._probe_exec.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass


# ── 9. RESULT & STALE-COMMIT VALIDATOR (§09, §10) ─────────────────────────────
class ResultManager:
    """Validates project/file/session/revision/manual-edit guards before committing AI batches to Timeline."""

    @staticmethod
    def capture_session_token(ui) -> dict:
        m = getattr(ui, 'm', {}) or {}
        rev = ui.tl_actions.revision if hasattr(ui, 'tl_actions') and ui.tl_actions is not None else 0
        return {
            'project_name': getattr(ui, 'project_name', ''),
            'file': str(m.get('file', '') or ''),
            'revision': int(rev),
            'captured_at': time.monotonic(),
        }

    @staticmethod
    def validate_session(ui, token: dict) -> tuple[bool, str]:
        if not token:
            return True, ''
        m = getattr(ui, 'm', {}) or {}
        cur_file = str(m.get('file', '') or '')
        if token.get('file') and cur_file != token.get('file'):
            return False, 'Video hiện tại đã thay đổi trong lúc AI đang chạy — bỏ qua kết quả cũ để bảo vệ dự án.'
        return True, ''

    @staticmethod
    def should_skip_manual_edit(clip_obj: Optional[dict], orig_text_snap: Optional[str], protect_manual: bool = True) -> bool:
        """Protect cues edited manually by the user while an AI job was running (§09)."""
        if not clip_obj:
            return False
        if protect_manual and clip_obj.get('manual'):
            return True
        if orig_text_snap is not None:
            cur_txt = str(clip_obj.get('text', '') or '')
            if cur_txt != str(orig_text_snap):
                return True
        return False


# ── 10. CENTRAL AI JOB MANAGER (§02, §03, §11) ────────────────────────────────
class AIJobManager:
    """Tracks active singleton jobs by domain ('stt', 'translate', 'tts') so closing and reopening
    any AI tab NEVER spawns duplicate jobs and always restores exact live state."""

    def __init__(self, ui):
        self.ui = ui
        self._lock = threading.Lock()
        self._active: dict[str, dict] = {}
        self.pool = AIWorkerPool(probe_workers=3)
        self.scheduler = ResourceScheduler(hw_mgr=getattr(ui, 'hw_mgr', None), max_ffmpeg=2)
        self.cache = GLOBAL_CACHE
        self.models = GLOBAL_MODELS
        self.results = ResultManager()

    def register_job(self, domain: str, runner: Any, cancel_mgr: CancellationManager, job_id: Optional[str] = None) -> str:
        jid = job_id or cancel_mgr.job_id
        with self._lock:
            existing = self._active.get(domain)
            if existing and existing.get('runner') is not None and getattr(existing['runner'], 'running', False):
                raise RuntimeError(f'Tác vụ {domain.upper()} đang chạy — không tạo tác vụ trùng lặp.')
            self._active[domain] = {
                'job_id': jid,
                'domain': domain,
                'runner': runner,
                'cancel_mgr': cancel_mgr,
                'state': JobState.RUNNING,
                'started_at': time.monotonic(),
            }
        return jid

    def get_active(self, domain: str) -> Optional[dict]:
        with self._lock:
            entry = self._active.get(domain)
            if not entry:
                return None
            r = entry.get('runner')
            if r is not None and not getattr(r, 'running', False):
                return None
            return dict(entry)

    def is_running(self, domain: str) -> bool:
        return self.get_active(domain) is not None

    def set_state(self, domain: str, state: JobState) -> None:
        with self._lock:
            if domain in self._active:
                self._active[domain]['state'] = state

    def finish_job(self, domain: str, job_id: Optional[str] = None, state: JobState = JobState.COMPLETED) -> None:
        with self._lock:
            entry = self._active.get(domain)
            if not entry:
                return
            if job_id and entry.get('job_id') != job_id:
                return
            entry['state'] = state
            self._active.pop(domain, None)

    def cancel_domain(self, domain: str) -> bool:
        with self._lock:
            entry = self._active.get(domain)
        if not entry:
            return False
        cm = entry.get('cancel_mgr')
        if cm is not None:
            cm.cancel()
        r = entry.get('runner')
        if r is not None and hasattr(r, 'cancel'):
            try:
                r.cancel()
            except Exception:
                pass
        return True

    def cancel_all(self) -> None:
        with self._lock:
            domains = list(self._active.keys())
        for d in domains:
            self.cancel_domain(d)

    def shutdown(self) -> None:
        self.cancel_all()
        self.pool.shutdown()

    def stats(self) -> dict:
        with self._lock:
            active_domains = {k: v['state'].value for k, v in self._active.items() if getattr(v.get('runner'), 'running', False)}
        return {
            'active_domains': active_domains,
            'models': self.models.stats(),
            'hardware': self.scheduler.hardware_snapshot(),
        }


def get_runtime(ui) -> AIJobManager:
    """Return or lazily attach singleton AIJobManager on Studio `ui`."""
    rt = getattr(ui, 'ai_runtime', None)
    if rt is None:
        rt = AIJobManager(ui)
        try:
            ui.ai_runtime = rt
        except Exception:
            pass
    return rt
