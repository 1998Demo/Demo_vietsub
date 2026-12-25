"""Standalone identity preview. No audio probes or API calls."""
import os
import time
import tkinter as tk
from startup import Artwork, BG, ease

def main():
    root=tk.Tk()
    root.title('DM Tool · Xem thử thương hiệu · Esc để đóng')
    root.resizable(False,False)
    canvas=tk.Canvas(root,width=760,height=440,bg=BG,highlightthickness=0)
    canvas.pack()
    art=Artwork(canvas)
    root.bind('<Escape>',lambda event:root.destroy())
    quiet=os.getenv('DM_REDUCED_MOTION')=='1'
    steps=[(0,0,.08,'Đang nạp bộ biên tập'),(.72,1,.30,'Đang kiểm tra FFmpeg'),
           (1.55,1,.49,'Đang kiểm tra ffprobe'),(2.2,2,.68,'Đang dựng giao diện'),
           (2.52,2,.81,'Đang dựng giao diện'),(2.88,2,.94,'Đang dựng giao diện'),
           (3.26,3,1,'Sẵn sàng')]
    start=last=time.perf_counter()
    progress=0
    def tick():
        nonlocal last,progress
        now=time.perf_counter()
        t=(now-start)%4
        if t<(last-start)%4:progress=0
        _,stage,goal,title=max(step for step in steps if step[0]<=t)
        progress=goal if quiet else ease(progress,goal,now-last)
        last=now
        art.update(t,progress,stage,title,'Xem thử   ·   Esc để đóng',quiet=quiet)
        root.after(80 if quiet else 16,tick)
    tick()
    root.mainloop()
if __name__=='__main__':main()
