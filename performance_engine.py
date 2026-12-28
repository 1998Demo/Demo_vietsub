"""DM Tool Performance Engine 2026:
- SmartAIScheduler: 5 independent bounded queues (stt, translation, review, tts, audio_sep)
- SmartResourceManager: real RAM/VRAM/Cache budget monitor & safe LRU eviction
- AutoQualityHysteresis: flicker-free Auto Preview Quality adaptation
- PerformanceMonitorDialog: compact real-time stats panel with [Ẩn thống kê] & [Xuất báo cáo hiệu suất]."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
from pathlib import Path
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb

import hardware_manager as HM
import playback_engine as PE

AI_QUEUES = ('stt', 'translation', 'review', 'tts', 'audio_sep')
QUEUE_LIMITS = {
    'stt': 1,          # Local Whisper / FunASR uses heavy RAM/VRAM
    'translation': 2,  # Respect API rate limits
    'review': 1,
    'tts': 1,          # Local TTS models share VRAM
    'audio_sep': 1,    # Demucs/MDX-Net heavy VRAM
}


class SmartAIScheduler:
    """Centralized concurrency-limited scheduler for all background AI tasks (§11)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._executors = {
            name: ThreadPoolExecutor(max_workers=lim, thread_name_prefix=f'dm_ai_{name}')
            for name, lim in QUEUE_LIMITS.items()
        }
        self._active = {name: 0 for name in AI_QUEUES}
        self._pending = {name: 0 for name in AI_QUEUES}
        self._completed = 0
        self._failed = 0
        self._cancel_flags = {}

    def submit(self, queue_name, fn, job_id=None, on_done=None, on_error=None):
        q = queue_name if queue_name in self._executors else 'translation'
        jid = job_id or f'{q}_{int(time.time() * 1000)}'
        ev = threading.Event()
        with self._lock:
            self._cancel_flags[jid] = ev
            self._pending[q] += 1

        def wrapped():
            with self._lock:
                self._pending[q] = max(0, self._pending[q] - 1)
                self._active[q] += 1
            try:
                if ev.is_set():
                    return None
                res = fn(ev)
                with self._lock:
                    self._completed += 1
                if on_done and not ev.is_set():
                    on_done(res)
                return res
            except Exception as exc:
                with self._lock:
                    self._failed += 1
                if on_error:
                    on_error(exc)
                return None
            finally:
                with self._lock:
                    self._active[q] = max(0, self._active[q] - 1)
                    self._cancel_flags.pop(jid, None)

        fut = self._executors[q].submit(wrapped)
        return jid, fut

    def cancel(self, job_id):
        with self._lock:
            ev = self._cancel_flags.get(job_id)
        if ev:
            ev.set()
            return True
        return False

    def cancel_all(self):
        with self._lock:
            evs = list(self._cancel_flags.values())
        for ev in evs:
            ev.set()

    def stats(self):
        with self._lock:
            return {
                'active_total': sum(self._active.values()),
                'pending_total': sum(self._pending.values()),
                'by_queue': {k: {'active': self._active[k], 'pending': self._pending[k]} for k in AI_QUEUES},
                'completed': self._completed,
                'failed': self._failed,
            }

    def shutdown(self):
        self.cancel_all()
        for ex in self._executors.values():
            ex.shutdown(wait=False, cancel_futures=True)


class AutoQualityHysteresis:
    """Prevents Auto Preview Quality from oscillating back and forth (§05)."""

    LEVELS = ('Full', '1/2', '1/4')

    def __init__(self):
        self.current_idx = 0  # Starts at 'Full'
        self._slow_streak = 0
        self._fast_streak = 0

    @property
    def active_level(self):
        return self.LEVELS[self.current_idx]

    def reset(self):
        self.current_idx = 0
        self._slow_streak = 0
        self._fast_streak = 0

    def observe(self, real_fps, src_fps, drop_pct, decode_ms=0.0, render_ms=0.0, vram_pressure=False, ram_pressure=False):
        """Observe one playback window using decode time, render time, dropped frames & RAM/VRAM headroom (§09)."""
        if src_fps <= 0:
            return self.active_level
        frame_budget_ms = 1000.0 / max(1.0, src_fps)
        ratio = real_fps / max(1.0, src_fps)
        over_budget = (decode_ms + render_ms) > (frame_budget_ms * 1.15)
        if ratio < 0.78 or drop_pct > 12.0 or over_budget or (vram_pressure and drop_pct > 4.0) or ram_pressure:
            self._slow_streak += 1
            self._fast_streak = 0
            if self._slow_streak >= 3 and self.current_idx < len(self.LEVELS) - 1:
                self.current_idx += 1
                self._slow_streak = 0
        elif ratio >= 0.94 and drop_pct < 2.0 and not vram_pressure and not ram_pressure:
            self._fast_streak += 1
            self._slow_streak = 0
            if self._fast_streak >= 6 and self.current_idx > 0:
                self.current_idx -= 1
                self._fast_streak = 0
        else:
            self._slow_streak = max(0, self._slow_streak - 1)
        return self.active_level


class SmartResourceManager:
    """Monitors RAM, VRAM, and disk/memory caches; evicts safely when near limits (§14)."""

    def __init__(self, ui):
        self.ui = ui
        self.ram_warn_pct = 88

    def snapshot(self):
        hw_mgr = getattr(self.ui, 'hw_mgr', None)
        if hw_mgr is not None:
            hw_mgr.refresh_ram_and_cpu()
            hw_mgr.poll_nvidia_async(min_interval_s=2.0)
            hs = hw_mgr.summary_dict()
        else:
            hs = {}
        ram = PE.get_system_ram_info()
        hw = getattr(self.ui, 'hw_accel', None)
        cache_mb = PE.dir_size_mb(PE.CACHE_ROOT) + PE.dir_size_mb(PE.PROXY_ROOT)
        sched = getattr(self.ui, 'ai_scheduler', None)
        ai_st = sched.stats() if sched else {'active_total': 0, 'pending_total': 0}
        vb = hs.get('vram_budget', {})
        rb = hs.get('ram_budget', {})
        return {
            'mode': hs.get('mode', 'Điều phối tự động'),
            'cpu_name': hs.get('cpu_name', 'CPU'),
            'cpu_threads': hs.get('cpu_threads', 0),
            'cpu_pct': hs.get('cpu_pct', 0.0),
            'ram_used_gb': hs.get('ram_used_gb', round(ram[0], 2) if ram else 0.0),
            'ram_total_gb': hs.get('ram_total_gb', round(ram[1], 2) if ram else 0.0),
            'ram_pct': hs.get('ram_pct', ram[2] if ram else 0),
            'ram_video_budget_mb': rb.get('video_cache_mb', 512),
            'ram_tw_budget_mb': rb.get('thumb_wave_cache_mb', 256),
            'ram_pressure': rb.get('ram_pressure', False),
            'gpu_name': hs.get('gpu_name', hw.gpu_name if hw else 'N/A'),
            'gpu_driver': hs.get('gpu_driver', ''),
            'gpu_util_pct': hs.get('gpu_util_pct', hw.gpu_util_pct if hw else None),
            'nvdec_util_pct': hs.get('nvdec_util_pct', 0),
            'nvenc_util_pct': hs.get('nvenc_util_pct', 0),
            'nvenc_encoders': hs.get('nvenc_encoders', []),
            'nvdec_codecs': hs.get('nvdec_codecs', []),
            'vram_used_mb': vb.get('vram_used_mb', hw.vram_used_mb if hw else 0),
            'vram_total_mb': vb.get('vram_total_mb', hw.vram_total_mb if hw else 0),
            'vram_free_mb': vb.get('vram_free_mb', 0),
            'vram_reserve_mb': vb.get('player_reserve_mb', 0),
            'vram_pressure': vb.get('vram_pressure', False),
            'disk_cache_mb': round(cache_mb, 1),
            'thumb_sources': len(getattr(self.ui, 'thumb_raw', {})),
            'wave_sources': len(getattr(self.ui, 'wave', {})),
            'ai_active': ai_st['active_total'],
            'ai_pending': ai_st['pending_total'],
        }

    def trim_idle_caches(self, keep_file=''):
        """Safely release cached thumbnails/waveforms for closed videos (NEVER evicts active video)."""
        evicted = 0
        for store_name in ('thumb_raw', 'thumb', 'wave'):
            store = getattr(self.ui, store_name, None)
            if not isinstance(store, dict) or len(store) <= 3:
                continue
            for k in list(store.keys()):
                if k != keep_file:
                    store.pop(k, None)
                    evicted += 1
                    if len(store) <= 2:
                        break
        scaled = getattr(self.ui, 'thumb_scaled', None)
        if isinstance(scaled, dict) and len(scaled) > 8:
            scaled.clear()
        return evicted


def export_performance_report(ui, dest_path):
    """Export real hardware + playback + AI + cache diagnostics to JSON."""
    st = ui.perf_stats
    res = ui.resource_mgr.snapshot() if hasattr(ui, 'resource_mgr') else {}
    report = {
        'generated_at': datetime.now().isoformat(timespec='seconds'),
        'video': {
            'file': Path(ui.m['file']).name if ui.m.get('file') else '',
            'resolution': f"{ui.m.get('w', 0)}x{ui.m.get('h', 0)}",
            'src_fps': round(st.src_fps, 2),
        },
        'playback': {
            'real_fps': round(st.real_fps, 2),
            'dropped_frames': st.dropped_frames,
            'drop_pct': round(st.drop_pct, 2),
            'avg_decode_ms': round(st.avg_decode_ms, 2),
            'avg_render_ms': round(st.avg_render_ms, 2),
            'av_drift_ms': round(st.av_drift_ms, 2),
            'decoder': st.decoder_label,
            'preview_quality': st.active_quality,
            'proxy': ui.proxy_mgr.status_text if hasattr(ui, 'proxy_mgr') else 'Tắt',
        },
        'resources': res,
    }
    p = Path(dest_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf8')
    return report


def open_performance_monitor(ui):
    """Cài đặt → Hiệu suất & Phần cứng: Live NVIDIA/RAM/CPU telemetry + 4 Orchestration Modes (§11)."""
    existing = getattr(ui, 'perf_mon_win', None)
    if existing and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        return existing

    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Cài đặt → Hiệu suất & Phần cứng (NVIDIA Smart) — TunVN')
    win.transient(ui.r)
    win.geometry('540x480')
    win.resizable(False, False)
    ui.perf_mon_win = win
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    f = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    f.pack(fill='both', expand=True)
    tk.Label(f, text='⚡  Hiệu suất & Phần cứng (NVIDIA Smart Performance)', bg=p['modal_bg'], fg=p['accent'],
             font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 6))

    # 4 Orchestration Modes (§11)
    mode_row = tk.Frame(f, bg=p['modal_bg'])
    mode_row.pack(fill='x', pady=(0, 8))
    mode_btns = {}
    hw_mgr = getattr(ui, 'hw_mgr', None)

    def _set_mode(m_name):
        if hw_mgr is not None:
            hw_mgr.set_mode(m_name)
        for mk, mb_w in mode_btns.items():
            mb_w.config(
                bg=p['accent'] if mk == m_name else p['card_bg'],
                fg=p['active_button_text'] if mk == m_name else p['text_primary'],
            )
        ui.status(f'Chế độ điều phối phần cứng: {m_name}')

    cur_m = hw_mgr.mode if hw_mgr else 'Điều phối tự động'
    for m_name in HM.ORCHESTRATION_MODES:
        b = tk.Button(
            mode_row, text=m_name, command=lambda mn=m_name: _set_mode(mn),
            bg=p['accent'] if m_name == cur_m else p['card_bg'],
            fg=p['active_button_text'] if m_name == cur_m else p['text_primary'],
            bd=0, padx=8, pady=4, font=('Segoe UI Semibold', -10), cursor='hand2',
        )
        b.pack(side='left', padx=(0, 4))
        mode_btns[m_name] = b

    info_lbl = tk.Label(f, text='', bg=p['secondary_panel_bg'], fg=p['text_primary'],
                        font=('Consolas', -10), justify='left', anchor='nw', padx=10, pady=10)
    info_lbl.pack(fill='both', expand=True)

    timer_id = [None]

    def tick():
        if not win.winfo_exists():
            return
        st = ui.perf_stats
        rs = ui.resource_mgr.snapshot() if hasattr(ui, 'resource_mgr') else {}
        nvenc_list = ', '.join(rs.get('nvenc_encoders') or []) or 'CPU libx264'
        lines = [
            f"CPU                 : {rs.get('cpu_name', 'CPU')[:38]} ({rs.get('cpu_pct', 0):.0f}%)",
            f"RAM (Budget động)   : {rs.get('ram_used_gb', 0):.2f} / {rs.get('ram_total_gb', 0):.2f} GB ({rs.get('ram_pct', 0)}%) • Cache {rs.get('ram_video_budget_mb', 512)}/{rs.get('ram_tw_budget_mb', 256)} MB",
            f"GPU NVIDIA          : {rs.get('gpu_name', 'N/A')} (Driver {rs.get('gpu_driver', '—')})",
            f"VRAM (Dự phòng)     : {rs.get('vram_used_mb', 0)} / {rs.get('vram_total_mb', 0)} MiB • Trống {rs.get('vram_free_mb', 0)} MiB (Giữ {rs.get('vram_reserve_mb', 0)} MiB)",
            f"NVDEC / NVENC       : NVDEC {rs.get('nvdec_util_pct', 0)}%  •  NVENC {rs.get('nvenc_util_pct', 0)}% ({nvenc_list})",
            f"Decoder hiện tại    : {st.decoder_label}",
            f"FPS Preview / Drop  : {st.real_fps:.1f} / {st.src_fps:.1f} fps  •  Drop {st.dropped_frames} ({st.drop_pct:.1f}%)",
            f"Decode / Render     : {st.avg_decode_ms:.1f} ms / {st.avg_render_ms:.1f} ms  •  A/V Sync {st.av_drift_ms:+.1f} ms",
            f"Preview Quality     : {st.active_quality}  •  Proxy: {ui.proxy_mgr.status_text}",
            f"Cache đĩa / AI      : {rs.get('disk_cache_mb', 0):.1f} MB  •  AI Workers: {rs.get('ai_active', 0)} chạy / {rs.get('ai_pending', 0)} chờ",
        ]
        info_lbl.config(text='\n'.join(lines))
        timer_id[0] = win.after(1000, tick)

    def do_export():
        fp = fd.asksaveasfilename(parent=win, defaultextension='.json', initialfile='tunvn_performance_report.json',
                                  filetypes=[('JSON Report', '*.json')])
        if not fp:
            return
        export_performance_report(ui, fp)
        mb.showinfo('Đã xuất báo cáo', f'Đã lưu báo cáo hiệu suất tại:\n{fp}', parent=win)

    def close_mon():
        if timer_id[0]:
            try:
                win.after_cancel(timer_id[0])
            except Exception:
                pass
        ui.perf_mon_win = None
        win.destroy()

    foot = tk.Frame(f, bg=p['modal_bg'])
    foot.pack(fill='x', pady=(10, 0))
    tk.Button(foot, text='Ẩn thống kê', command=close_mon, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=10, pady=5, cursor='hand2').pack(side='left')
    tk.Button(foot, text='Xuất báo cáo hiệu suất', command=do_export, bg=p['accent'], fg=p['active_button_text'],
              bd=0, padx=12, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')

    win.protocol('WM_DELETE_WINDOW', close_mon)
    tick()
    return win
