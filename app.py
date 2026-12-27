import traceback
from pathlib import Path
import tkinter as tk
from tkinter import messagebox as mb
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
    root.mainloop()


if __name__ == '__main__':
    main()
