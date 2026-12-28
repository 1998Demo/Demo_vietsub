import sys
import threading
import time
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import messagebox as mb
import version_info
version_info.setup_frozen_environment()
import crash_logger
import branding_manager


def _install_crash_guards(root):
    crash_logger.init_crash_logging(root)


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
        log_p = crash_logger.get_logs_dir() / 'crash.log'
        crash_logger.log_exception('STARTUP_ERROR', type(exc), exc, exc.__traceback__)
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
