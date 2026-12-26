import tkinter as tk
from studio import Studio

if __name__=='__main__':
    root=tk.Tk()
    root.editor=Studio(root)
    root.mainloop()
