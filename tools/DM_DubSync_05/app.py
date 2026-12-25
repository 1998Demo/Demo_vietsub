import sys

def main():
    import tkinter as tk
    from startup import Launcher
    root=tk.Tk()
    splash=Launcher(root,tk)
    root.mainloop()

if __name__=='__main__':
    try:
        main()
    except Exception:
        import traceback
        error=traceback.format_exc()
        if sys.stderr: print(error,file=sys.stderr)
        if sys.platform=='win32':
            import ctypes
            ctypes.windll.user32.MessageBoxW(0,error,'DM Tool • Startup',16)
        raise SystemExit(1)
