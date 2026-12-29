"""DM Tun VN • Full Workspace Reset & Session Isolation Engine.
- Unique per-session `session_id` isolating every async AI/FFmpeg/Preview worker (late results from deleted videos are dropped!)
- Centralized 12-step atomic `reset_workspace()` clearing ALL tracks, Preview, Timeline, Undo/Redo, internal clipboard,
  recovery checkpoints, and session temp cache while 100% preserving user config, API keys, models, themes, and disk source files!
- Theme-synced compact confirmation dialog + 2-second non-blocking corner toast."""
from pathlib import Path
import shutil
import threading
import time
import tkinter as tk
import uuid

SESSION_CACHE_ROOT = Path.home() / '.dm_editor' / 'cache' / 'sessions'
AUTOSAVE_FILES = (
    Path.home() / '.dm_editor' / 'autosave_session.json',
    Path.home() / '.dm_editor' / 'recovery_session.json',
    Path.home() / '.dm_editor' / 'voice_checkpoint.json',
)

_RESET_LOCK = threading.Lock()


def new_session_id():
    return f'sess_{uuid.uuid4().hex[:12]}'


def session_cache_dir(session_id):
    return SESSION_CACHE_ROOT / str(session_id or 'default')


def is_session_valid(ui, expected_sid, expected_file=None):
    """Return True iff `expected_sid` is still the active workspace session (prevents cross-video contamination)."""
    if not expected_sid:
        return True
    cur_sid = getattr(ui, 'session_id', None)
    if cur_sid != expected_sid:
        return False
    if expected_file is not None:
        cur_f = (ui.m.get('file') or '').strip()
        if expected_file and cur_f != expected_file:
            return False
    return True


def _cleanup_dir_bg(path_obj):
    """Clean ONLY a specific old Session_ID temp folder on a background thread (never touches Windows TEMP or source files)."""
    p = Path(path_obj)
    if not p.exists():
        return
    try:
        # Safety check: strictly inside SESSION_CACHE_ROOT!
        if SESSION_CACHE_ROOT.resolve() not in p.resolve().parents:
            return
    except Exception:
        return

    def _work():
        for _ in range(4):
            try:
                shutil.rmtree(p, ignore_errors=False)
                return
            except Exception:
                time.sleep(0.35)
        shutil.rmtree(p, ignore_errors=True)

    threading.Thread(target=_work, daemon=True, name='dm_session_cleanup').start()


def confirm_workspace_reset(ui, title='Xóa video và làm mới phiên?',
                            body='Toàn bộ nội dung trên Timeline, phụ đề, bản dịch,\ngiọng lồng tiếng và hiệu ứng của phiên hiện tại\nsẽ bị xóa. Video gốc trên máy tính vẫn được giữ nguyên.'):
    """Compact Theme-synced confirmation dialog with [Hủy] and [Xóa và làm mới] (no Save Project prompt!)."""
    p = ui.tm.colors
    res = {'ok': False}
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title(title)
    win.transient(ui.r)
    win.grab_set()
    win.resizable(False, False)

    w, h = 440, 190
    x = max(20, ui.r.winfo_rootx() + (ui.r.winfo_width() - w) // 2)
    y = max(20, ui.r.winfo_rooty() + (ui.r.winfo_height() - h) // 2)
    win.geometry(f'{w}x{h}+{x}+{y}')

    fr = tk.Frame(win, bg=p['modal_bg'], padx=18, pady=16)
    fr.pack(fill='both', expand=True)
    tk.Label(fr, text=title, bg=p['modal_bg'], fg=p['text_primary'],
             font=('Segoe UI Semibold', -14), anchor='w').pack(fill='x', pady=(0, 8))
    tk.Label(fr, text=body, bg=p['modal_bg'], fg=p['text_secondary'],
             font=('Segoe UI', -11), justify='left', anchor='w').pack(fill='x', pady=(0, 16))

    bar = tk.Frame(fr, bg=p['modal_bg'])
    bar.pack(fill='x', side='bottom')

    def _yes():
        res['ok'] = True
        win.destroy()

    def _no():
        res['ok'] = False
        win.destroy()

    tk.Button(bar, text='Xóa và làm mới', command=_yes, bg=p['status_err'], fg='#FFFFFF',
              bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI Semibold', -11)).pack(side='right')
    tk.Button(bar, text='Hủy', command=_no, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI', -11)).pack(side='right', padx=(0, 8))
    win.bind('<Escape>', lambda _e: _no())
    win.bind('<Return>', lambda _e: _yes())
    win.wait_window()
    return res['ok']


def show_reset_toast(ui, msg='✓ Đã làm mới phiên làm việc.\n  Sẵn sàng nhập video mới.', ms=2200):
    """Show a sleek auto-dismissing corner toast inside the main window."""
    try:
        p = ui.tm.colors
        old = getattr(ui, '_reset_toast_w', None)
        if old and old.winfo_exists():
            old.destroy()
        tw = tk.Frame(ui.r, bg=p['accent_bg'], padx=14, pady=9,
                      highlightthickness=1, highlightbackground=p['status_ok'])
        tk.Label(tw, text=msg, bg=p['accent_bg'], fg=p['status_ok'],
                 font=('Segoe UI Semibold', -11), justify='left').pack()
        tw.place(relx=1.0, rely=1.0, anchor='se', x=-18, y=-42)
        tw.lift()
        ui._reset_toast_w = tw
        ui.r.after(ms, lambda w=tw: w.destroy() if w.winfo_exists() else None)
    except Exception:
        pass


def render_empty_preview(ui):
    """Render clean Theme-synced empty Preview state with [+ Nhập Media] button."""
    try:
        v = ui.view
        v.delete('all')
        ui._view_img_id = None
        p = ui.tm.colors
        v.configure(bg=p.get('player_bg', p['app_bg']))
        vw = max(240, v.winfo_width())
        vh = max(180, v.winfo_height())
        cx, cy = vw // 2, vh // 2

        v.create_text(cx, cy - 36, text='🎬', fill=p['text_muted'], font=('Segoe UI Emoji', -28), tags='empty_prev')
        v.create_text(cx, cy, text='Chưa có video', fill=p['text_primary'],
                      font=('Segoe UI Semibold', -15), tags='empty_prev')
        v.create_text(cx, cy + 24, text='Kéo thả video hoặc nhấn Nhập Media để bắt đầu',
                      fill=p['text_muted'], font=('Segoe UI', -11), tags='empty_prev')
        btn = tk.Button(
            v, text='+ Nhập Media', command=ui.importer,
            bg=p['accent'], fg=p['active_button_text'], activebackground=p['accent_hover'],
            bd=0, padx=16, pady=7, cursor='hand2', font=('Segoe UI Semibold', -11),
        )
        v.create_window(cx, cy + 62, window=btn, tags='empty_prev')
    except Exception:
        pass


def has_active_session_content(ui):
    """Return True if workspace currently has any video, clips, or running AI tasks."""
    m = getattr(ui, 'm', {}) or {}
    if m.get('file') or m.get('clips'):
        return True
    if getattr(ui, 'busy', False):
        return True
    for attr in ('stt_win', 'translator_win', 'voice_win', 'export_win'):
        w = getattr(ui, attr, None)
        if w and getattr(w, 'runner', None) and getattr(w.runner, 'running', False):
            return True
    return False


def is_media_used_in_session(ui, media_paths):
    """Return True if any deleted media path matches the active project file or any Timeline clip."""
    norm_del = {str(Path(p).resolve()).lower() for p in (media_paths or []) if p}
    if not norm_del:
        return False
    m = getattr(ui, 'm', {}) or {}
    active_f = m.get('file') or ''
    if active_f:
        try:
            if str(Path(active_f).resolve()).lower() in norm_del:
                return True
        except Exception:
            if active_f.lower() in norm_del:
                return True
    for c in m.get('clips', []):
        cf = c.get('file') or ''
        if cf:
            try:
                if str(Path(cf).resolve()).lower() in norm_del:
                    return True
            except Exception:
                if cf.lower() in norm_del:
                    return True
    return False


def reset_workspace(ui, clear_media=False, show_toast=True):
    """Centralized 12-Step Full Workspace Reset (re-entrant safe, zero UI hang, 100% user-config preservation)."""
    if not _RESET_LOCK.acquire(blocking=False):
        return False
    try:
        # STEP 01 & 02: Identify & immediately invalidate old Session ID (blocks all late async writes!)
        old_sid = getattr(ui, 'session_id', None)
        old_video_file = (getattr(ui, 'm', {}) or {}).get('file', '')
        old_cache = session_cache_dir(old_sid) if old_sid else None
        ui.session_id = new_session_id()
        ui.epoch = getattr(ui, 'epoch', 0) + 1
        if hasattr(ui, 'ai_recovery') and ui.ai_recovery is not None:
            try:
                ui.ai_recovery.reset_for_workspace(old_video_file)
            except Exception:
                pass
        try:
            import session_recovery
            session_recovery.clear_recovery_snapshot()
        except Exception:
            pass

        # STEP 03: Stop playback, audio & ONLY session-owned FFmpeg processes
        try:
            ui.stop()
        except Exception:
            ui.playing = False
        if hasattr(ui, 'player') and ui.player is not None:
            try:
                ui.player.stop()
                if hasattr(ui.player, 'close'):
                    ui.player.close()
            except Exception:
                pass
        for proc in list(getattr(ui, 'procs', [])):
            try:
                if proc.poll() is None:
                    proc.terminate()
            except Exception:
                pass
        ui.procs = []

        # STEP 04: Cancel all active AI / Export / STT / TTS background workers cleanly
        ui.busy = False
        if hasattr(ui, 'ai_runtime') and ui.ai_runtime is not None:
            try:
                ui.ai_runtime.cancel_all()
            except Exception:
                pass
        for attr in ('stt_win', 'translator_win', 'voice_win', 'export_win'):
            win = getattr(ui, attr, None)
            if win is not None:
                runner = getattr(win, 'runner', None)
                if runner is not None and hasattr(runner, 'cancel'):
                    try:
                        runner.cancel()
                    except Exception:
                        pass
                try:
                    if win.winfo_exists():
                        win.destroy()
                except Exception:
                    pass
                setattr(ui, attr, None)

        if hasattr(ui, 'gemini') and hasattr(ui.gemini, '_cancel_events'):
            for ev in list(ui.gemini._cancel_events.values()):
                try:
                    ev.set()
                except Exception:
                    pass

        # STEP 05 & 06: Wipe ALL tracks, clips, keyframes, overlays, filters & session data
        ui.m = dict(
            clips=[], dur=0, hidden=[], locked=[], file='', audio='',
            w=0, h=0, fps=25, context='', canvas_aspect='9:16', canvas_fit='fit',
        )
        ui.at = 0
        ui.sel = None
        ui.ids = set()
        ui.region = None
        ui.bounds = []
        ui.hits = []
        ui.boxdrag = None
        ui.drag = None
        ui.zoom = 1
        ui.view_zoom = 1.0
        ui.view_pan = [0.0, 0.0]
        ui._last_frame = None
        ui._cached_disp_rgb = None
        ui.pic = None
        ui._blur_before_only = False
        ui._blur_split_compare = False

        # Clear session thumbnail, waveform, frame LRU, blur, playback & audio mixer RAM caches
        for d_attr in ('thumb', 'thumb_raw', 'thumb_scaled', 'wave', '_tl_text_ids', '_frame_lru'):
            obj = getattr(ui, d_attr, None)
            if isinstance(obj, dict):
                obj.clear()
        if hasattr(ui, '_pending_frame'):
            ui._pending_frame = None
        if hasattr(ui, 'playback_ctrl') and ui.playback_ctrl is not None and hasattr(ui.playback_ctrl, 'reset_empty'):
            try:
                ui.playback_ctrl.reset_empty()
            except Exception:
                pass
        if hasattr(ui, 'audio_mixer_engine') and ui.audio_mixer_engine is not None:
            try:
                ui.audio_mixer_engine.clear_session()
            except Exception:
                pass
        try:
            import timeline as _tl_mod
            if hasattr(_tl_mod, 'clear_waveform_cache'):
                _tl_mod.clear_waveform_cache()
        except Exception:
            pass
        try:
            import sys as _sys
            if 'blur_engine' in _sys.modules:
                _sys.modules['blur_engine'].clear_blur_caches()
        except Exception:
            pass
        try:
            import gc as _gc
            _gc.collect()
        except Exception:
            pass

        # STEP 07: Wipe Undo/Redo, Character Memory, internal editor clipboard (NEVER Windows clipboard!), autosave/recovery files
        ui.undo = []
        ui.redo = []
        ui.last_style_sync_msg = ''
        if hasattr(ui, 'char_memory') and ui.char_memory is not None and hasattr(ui.char_memory, 'reset_session'):
            ui.char_memory.reset_session()
        if hasattr(ui, 'audio_mixer_bar') and ui.audio_mixer_bar is not None:
            ui.audio_mixer_bar.reset_for_new_session(has_video=False)
        if hasattr(ui, 'color_panel') and ui.color_panel is not None:
            ui.color_panel.reset_for_new_session()
        if hasattr(ui, 'tl_actions') and ui.tl_actions is not None:
            ui.tl_actions.clipboard = []
            if hasattr(ui.tl_actions, 'bump_revision'):
                ui.tl_actions.bump_revision()
        if hasattr(ui, 'media_mgr') and ui.media_mgr is not None:
            if clear_media:
                ui.media_mgr.items.clear()
                ui.media_mgr.order.clear()
                ui.media_mgr.selected_ids.clear()
                ui.media_mgr.anchor_id = None
            ui.media_mgr.undo_stack.clear()
            ui.media_mgr.redo_stack.clear()
        for af in AUTOSAVE_FILES:
            try:
                if af.is_file():
                    af.unlink()
            except Exception:
                pass

        # STEP 08 & 09: Reset Header, Timecode, Timeline scrollbars, Panels & AI Assistant context
        ui.project_name = 'Untitled Project'
        if hasattr(ui, 'header') and ui.header is not None:
            ui.header.update_project_info('Untitled Project', 1920, 1080, 25)
        if hasattr(ui, 'details') and ui.details.winfo_exists():
            ui.details.configure(text='')
        if hasattr(ui, 'time') and ui.time.winfo_exists():
            ui.time.configure(text='00:00 / 00:00')
        if hasattr(ui, 'tl_vp') and ui.tl_vp is not None:
            ui.tl_vp.fit_video()
        if hasattr(ui, 'tl_hscroll') and ui.tl_hscroll is not None and ui.tl_hscroll.winfo_exists():
            ui.tl_hscroll.set_ratio(0.0)
        if hasattr(ui, 'tl') and ui.tl.winfo_exists():
            try:
                ui.tl.yview_moveto(0)
            except Exception:
                pass
        if hasattr(ui, 'reply'):
            ui.reply = 'Xin chào! Tôi là trợ lý AI của TunVN.\nChưa có video — hãy nhập Media để bắt đầu phiên làm việc mới.'

        # STEP 10: Single clean UI refresh across Preview, Timeline & side panels
        render_empty_preview(ui)
        try:
            ui.draw()
        except Exception:
            pass
        for pnl_attr in ('sub_style_panel', 'blur_panel', 'media_panel'):
            pnl = getattr(ui, pnl_attr, None)
            if pnl is not None and pnl.winfo_exists() and hasattr(pnl, 'render'):
                try:
                    pnl.render()
                except Exception:
                    pass
        try:
            ui.inspector()
        except Exception:
            pass
        ui.status('✓ Đã làm mới phiên làm việc • Sẵn sàng nhập video mới')

        # STEP 11: Clean old session temp directory in background thread
        if old_cache is not None:
            _cleanup_dir_bg(old_cache)

        # STEP 12: Non-blocking 2-second toast
        if show_toast:
            show_reset_toast(ui)
        return True
    finally:
        _RESET_LOCK.release()
