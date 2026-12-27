import sys
import traceback
from pathlib import Path
import tkinter as tk
from tkinter import messagebox as mb
import version_info
version_info.setup_frozen_environment()
import branding_manager
from studio import Studio


def main():
    root = tk.Tk()
    # Use alpha=0.0 instead of root.withdraw() so Win32 HWND stays mapped and
    # HeaderBar's overrideredirect/SetWindowLongW NEVER deadlocks on Windows!
    try:
        root.attributes('-alpha', 0.0)
    except Exception:
        pass

    splash = branding_manager.DMSplashScreen(root)
    splash.set_progress(30, 'Đang nạp giao diện & nhận diện thương hiệu DM Tun VN…', 'Khởi tạo')

    try:
        splash.set_progress(62, 'Đang khởi tạo Media Engine, Timeline & AI Providers…', 'Đang nạp')
        root.editor = Studio(root)
        splash.set_progress(100, 'Sẵn sàng làm việc!', 'Hoàn tất')
    except Exception as exc:
        splash.close_safe()
        try:
            root.attributes('-alpha', 1.0)
        except Exception:
            pass
        log_p = Path.home() / '.dm_editor' / 'startup_error.log'
        try:
            log_p.parent.mkdir(parents=True, exist_ok=True)
            log_p.write_text(traceback.format_exc(), encoding='utf-8')
        except Exception:
            pass
        mb.showerror(branding_manager.APP_NAME, f'Lỗi khởi động ứng dụng:\n{exc}\n\nChi tiết: {log_p}')
        root.destroy()
        return
    finally:
        splash.close_safe()

    try:
        root.attributes('-alpha', 1.0)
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
                if out_f is not None:
                    out_f.write_text(
                        f"TUNVN_SMOKE_OK|version={meta.get('version')}|commit={meta.get('commit')}|stt_fw={fw_ok}|tts_vn={vn_ok}|exe={sys.executable}\n",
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
