import tkinter as tk
import branding_manager
from studio import Studio


def main():
    root = tk.Tk()
    root.withdraw()
    splash = branding_manager.DMSplashScreen(root)
    splash.set_progress(25, 'Đang nạp giao diện & nhận diện thương hiệu DM Tun VN…', 'Khởi tạo')
    root.update()
    splash.set_progress(62, 'Đang khởi tạo Media Engine, Timeline & AI Providers…', 'Đang nạp')
    root.editor = Studio(root)
    splash.set_progress(100, 'Sẵn sàng làm việc!', 'Hoàn tất')
    root.update()
    splash.destroy()
    root.deiconify()
    root.mainloop()


if __name__ == '__main__':
    main()
