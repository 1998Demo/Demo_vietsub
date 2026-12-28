import sys
import threading
import time
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import messagebox as mb
import version_info
version_info.setup_frozen_environment()
import branding_manager


def _log_crash(tag, exc_text):
    try:
        log_p = Path.home() / '.dm_editor' / 'crash.log'
        log_p.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime('%Y-%m-%d %H:%M:%S')
        with open(log_p, 'a', encoding='utf-8') as f:
            f.write(f'\n=== [{stamp}] {tag} ===\n{exc_text}\n')
    except Exception:
        pass


def _install_crash_guards(root):
    def _sys_hook(exc_type, exc_value, exc_tb):
        txt = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _log_crash('UNHANDLED_EXCEPTION', txt)

    def _thread_hook(args):
        txt = ''.join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
        _log_crash(f'THREAD_EXCEPTION ({getattr(args.thread, "name", "worker")})', txt)

    def _tk_callback_hook(exc_type, exc_value, exc_tb):
        txt = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _log_crash('TK_CALLBACK_EXCEPTION', txt)
        try:
            ed = getattr(root, 'editor', None)
            if ed is not None and hasattr(ed, 'status'):
                ed.status(f'Đã bắt lỗi giao diện an toàn: {exc_value}')
        except Exception:
            pass

    sys.excepthook = _sys_hook
    if hasattr(threading, 'excepthook'):
        threading.excepthook = _thread_hook
    root.report_callback_exception = _tk_callback_hook


def main():
    root = tk.Tk()
    _install_crash_guards(root)
    # Use alpha=0.0 instead of root.withdraw() so Win32 HWND stays mapped and
    # HeaderBar's overrideredirect/SetWindowLongW NEVER deadlocks on Windows!
    try:
        root.attributes('-alpha', 0.0)
    except Exception:
        pass

    splash = branding_manager.DMSplashScreen(root)
    splash.set_progress(18, '01. Khởi tạo nhân TV TunVN…', 'Khởi động nhanh')

    try:
        splash.set_progress(45, '02. Nạp Media Engine & Timeline…', 'Đang nạp')
        from studio import Studio
        splash.set_progress(72, '03. Khởi tạo không gian làm việc…', 'Đang nạp')
        root.editor = Studio(root)
        splash.set_progress(100, '04. Sẵn sàng làm việc!', 'Hoàn tất')
    except Exception as exc:
        splash.close_safe()
        try:
            root.attributes('-alpha', 1.0)
        except Exception:
            pass
        log_p = Path.home() / '.dm_editor' / 'startup_error.log'
        tb_txt = traceback.format_exc()
        _log_crash('STARTUP_ERROR', tb_txt)
        try:
            log_p.parent.mkdir(parents=True, exist_ok=True)
            log_p.write_text(tb_txt, encoding='utf-8')
        except Exception:
            pass
        mb.showerror(branding_manager.APP_NAME, f'Lỗi khởi động ứng dụng:\n{exc}\n\nChi tiết: {log_p}')
        root.destroy()
        return
    finally:
        splash.close_safe()
        try:
            root.attributes('-alpha', 1.0)
            root.deiconify()
        except Exception:
            pass

    root.lift()
    root.focus_force()
    if '--smoke-check' in sys.argv:
        meta = version_info.load_version_meta()
        out_f = None
        for idx, a in enumerate(sys.argv):
            if a == '--smoke-out' and idx + 1 < len(sys.argv):
                out_f = Path(sys.argv[idx + 1])
        def _finish_smoke():
            try:
                fw_ok = 'ok'
                try:
                    import faster_whisper, ctranslate2  # noqa: F401
                except Exception as fw_exc:
                    fw_ok = f'err:{fw_exc}'
                vn_ok = 'ok'
                try:
                    import vieneu, vn_tts_normalizer  # noqa: F401
                except Exception as vn_exc:
                    vn_ok = f'err:{vn_exc}'
                mods_ok = 'ok'
                try:
                    for _mn in (
                        'export_dialog', 'stt_studio', 'voice_studio', 'subtitle_style_panel',
                        'subtitle_renderer', 'blur_panel', 'color_panel', 'gemini_settings_dialog',
                        'chatgpt_account_dialog', 'translator_dialog_v2', 'ollama_manager', 'workspace_reset',
                    ):
                        __import__(_mn)
                except Exception as m_exc:
                    mods_ok = f'err:{m_exc}'
                if out_f is not None:
                    out_f.write_text(
                        f"TUNVN_SMOKE_OK|version={meta.get('version')}|commit={meta.get('commit')}|stt_fw={fw_ok}|tts_vn={vn_ok}|mods={mods_ok}|exe={sys.executable}\n",
                        encoding='utf-8',
                    )
            finally:
                try:
                    root.editor.close()
                except Exception:
                    root.destroy()
        root.after(600, _finish_smoke)
    root.mainloop()


if __name__ == '__main__':
    main()
