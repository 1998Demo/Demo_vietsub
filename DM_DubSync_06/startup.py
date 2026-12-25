"""DM startup. No Tcl/Tk calls from the probe thread."""
import importlib
import math
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

STAGES=('Nạp bộ biên tập','Kiểm tra âm thanh','Dựng giao diện')
import identity
BG='#0b0b11'
WHITE='#faf8ff'
MUTED='#abaaba'
PINK=identity.read()['accent']
GREEN='#42e2b2'

def blend(a,b,t):
    return '#'+''.join(f'{round(int(a[i:i+2],16)*(1-t)+int(b[i:i+2],16)*t):02x}' for i in (1,3,5))

def ease(previous,goal,seconds):
    """Exact exponential integration, independent of the frame rate."""
    gap=goal-previous
    return goal if gap<0.0008 else previous+gap*(-math.expm1(-max(0,seconds)*13))

def probe(name):
    path=shutil.which(name)
    if not path:
        raise RuntimeError('Chưa tìm thấy '+name+' trong PATH')
    try:
        result=subprocess.run([path,'-version'],capture_output=True,timeout=6,
            creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except subprocess.TimeoutExpired:
        raise RuntimeError(name+' không phản hồi trong 6 giây') from None
    if result.returncode or not result.stdout.startswith((name+' version').encode()):
        raise RuntimeError(name+' không chạy được')
    return result.stdout.decode(errors='replace').splitlines()[0][:72]

def prepare(events,cancel):
    try:
        for name in ('quality','engine','review','editor'):
            if cancel.is_set():return
            importlib.import_module(name)
        events.put(('stage',1,.30,'Đang kiểm tra FFmpeg'))
        errors=[]
        for name,progress in [('ffmpeg',.49),('ffprobe',.68)]:
            if cancel.is_set():return
            try:
                version=probe(name)
                events.put(('info',version))
            except (OSError,RuntimeError) as exc:
                errors.append(str(exc))
            events.put(('stage',1,progress,'Đang kiểm tra ffprobe' if name=='ffmpeg' else 'Đã kiểm tra âm thanh'))
        events.put(('limited',errors) if errors else ('build',))
    except Exception as exc:
        events.put(('error',f'{type(exc).__name__}: {exc}'))

class Artwork:
    """All canvas items are allocated once and reused until the editor opens."""
    def __init__(self,c):
        self.c=c
        def text(x,y,label,size,color=WHITE,bold=False,anchor='w'):
            return c.create_text(x,y,text=label,fill=color,anchor=anchor,
                font=('Segoe UI',-size,'bold' if bold else 'normal'))
        c.create_rectangle(0,0,759,439,outline='#42303f',fill=BG)
        self.emblem=identity.Emblem(c,text)
        self.label=text(35,277,'Đang nạp bộ biên tập',17,WHITE,True)
        self.percent=text(724,277,'0%',23,WHITE,True,'e')
        c.create_line(38,306,722,306,width=8,fill='#30303f',capstyle='round')
        self.bar=c.create_line(38,306,38,306,width=8,fill=PINK,capstyle='round')
        self.dot=c.create_oval(35,303,41,309,fill=WHITE,outline='')
        self.steps=[]
        for i,name in enumerate(STAGES):
            x=36+i*238
            self.steps.append((text(x,346,'0'+str(i+1),13,MUTED,True),text(x+30,346,name,14,MUTED)))
        c.create_line(32,376,728,376,fill='#292932')
        self.note=text(35,406,'Đang khởi động',13,MUTED)
        self.time=text(722,406,'0,0 s',13,MUTED,False,'e')
        self.old=None
    def update(self,t,p,stage,title,note,limited=False,quiet=False):
        c=self.c
        self.emblem.animate(t,quiet)
        x=38+684*p
        c.coords(self.bar,38,306,x,306)
        c.coords(self.dot,x-3,303,x+3,309)
        pct=100 if p>=1 else int(p*100)
        key=(stage,title,note,pct,int(t*10),limited)
        if key==self.old:return
        self.old=key
        for obj,val in [(self.percent,f'{pct}%'),(self.label,title),(self.note,note),(self.time,f'{t:.1f} s'.replace('.',','))]:
            c.itemconfigure(obj,text=val)
        for i,(n,label) in enumerate(self.steps):
            color='#ffbb66' if i==1 and limited else GREEN if i<stage else PINK if i==stage else MUTED
            c.itemconfigure(n,fill=color,text='!' if i==1 and limited else '✓' if i<stage else f'0{i+1}')
            c.itemconfigure(label,fill=WHITE if i<=stage else MUTED)

class Launcher:
    def __init__(self,root,tk):
        self.root=root
        self.tk=tk
        root.withdraw()
        self.window=tk.Toplevel(root)
        self.window.overrideredirect(True)
        x=max(0,(root.winfo_screenwidth()-760)//2)
        y=max(0,(root.winfo_screenheight()-440)//2)
        self.window.geometry(f'760x440+{x}+{y}')
        self.window.configure(bg=BG)
        self.canvas=tk.Canvas(self.window,width=760,height=440,bg=BG,highlightthickness=0)
        self.canvas.pack()
        self.art=Artwork(self.canvas)
        self.window.bind('<Escape>',self.close)
        self.window.protocol('WM_DELETE_WINDOW',self.close)
        self.window.bind('<ButtonPress-1>',self.drag_start)
        self.window.bind('<B1-Motion>',self.drag)
        self.actions=tk.Frame(self.window,bg=BG)
        self.cancel=threading.Event()
        self.active=True
        self.quiet=os.getenv('DM_REDUCED_MOTION')=='1'
        self.start()
        self.window.after(1,self.tick)
    def drag_start(self,e):
        self.offset=(e.x_root-self.window.winfo_x(),e.y_root-self.window.winfo_y())
    def drag(self,e):
        if hasattr(self,'offset'):
            x,y=self.offset
            self.window.geometry(f'+{max(0,e.x_root-x)}+{max(0,e.y_root-y)}')
    def start(self):
        self.cancel.set()
        self.cancel=threading.Event()
        self.events=queue.Queue()
        self.actions.place_forget()
        self.at=self.last=self.deadline=time.perf_counter()
        self.stage=0
        self.progress=0.
        self.goal=.08
        self.title='Đang nạp bộ biên tập'
        self.note='Esc để đóng   ·   Kiểm tra trên máy'
        self.limited=False
        self.ready=None
        self.building=False
        self.logs=[]
        threading.Thread(target=prepare,args=(self.events,self.cancel),daemon=True).start()
    def problem(self,errors,allow):
        self.logs.extend(errors)
        self.limited=allow
        self.title='Thiếu công cụ âm thanh' if allow else 'Không thể khởi động'
        self.note=''
        for b in self.actions.winfo_children():b.destroy()
        tk=self.tk
        def button(name,command):
            tk.Button(self.actions,text=name,command=command,bg='#33202f',fg=WHITE,activebackground=PINK,
                activeforeground=WHITE,bd=0,padx=10,pady=5,cursor='hand2').pack(side='right',padx=3)
        button('Đóng',self.close)
        if allow:
            button('Chỉ sửa lời',lambda:self.build(True))
            button('Thử lại',self.start)
        from tkinter import messagebox
        button('Chi tiết',lambda:messagebox.showinfo('Kiểm tra khởi động','\n'.join(self.logs),parent=self.window))
        tk.Label(self.actions,text=errors[0][:40],fg='#ffbd85',bg=BG).pack(side='left')
        self.actions.place(x=22,y=382,width=716,height=50)
    def build(self,limited):
        if self.building:return
        self.building=True
        self.actions.place_forget()
        self.stage=2
        self.title='Đang dựng giao diện'
        self.note='Chế độ văn bản' if limited else 'Âm thanh đã sẵn sàng'
        from editor import build
        steps=build(self.root,limited)
        def part():
            try:
                self.goal=.68+.30*next(steps)
                self.window.after(1,part)
            except StopIteration:
                self.stage=3
                self.goal=1.
                self.title='Sẵn sàng'
                self.ready=time.perf_counter()
            except Exception as exc:
                self.problem([str(exc)],False)
        self.window.after(1,part)
    def tick(self):
        if not self.active:return
        now=time.perf_counter()
        while not self.events.empty():
            tag,*data=self.events.get_nowait()
            if tag=='stage':self.stage,self.goal,self.title=data
            elif tag=='info':self.logs.append(data[0])
            elif tag=='build':self.build(False)
            elif tag=='limited':self.problem(data[0],True)
            elif tag=='error':self.problem(data,False)
        self.progress=self.goal if self.quiet else ease(self.progress,self.goal,now-self.last)
        self.last=now
        if self.ready and self.progress>=.996:self.progress=1.
        self.art.update(now-self.at,self.progress,self.stage,self.title,self.note,self.limited,self.quiet)
        if self.ready and self.progress>=1:
            self.active=False
            self.window.after(45,self.reveal)
            return
        interval=1/(12 if self.quiet else 60)
        self.deadline+=interval
        end=time.perf_counter()
        if self.deadline<end:self.deadline=end+interval
        self.window.after(max(1,round((self.deadline-end)*1000)),self.tick)
    def reveal(self):
        self.root.deiconify()
        self.root.lift()
        if self.art.emblem.logo is not None:
            self.root.iconphoto(True,self.art.emblem.logo)
        self.window.destroy()
    def close(self,*args):
        self.active=False
        self.cancel.set()
        self.root.destroy()
