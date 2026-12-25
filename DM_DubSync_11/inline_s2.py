"""Direct S2 controls. Keep edits synchronous and preview rendering off Tk."""
import base64,queue,threading
import tkinter as tk
from tkinter import ttk,font,colorchooser
from copy import deepcopy
import lettering as lt

RANGES={'size':(8,240),'outline':(0,20),'shadow':(0,20),'x':(0,100),'y':(0,100)}
def change(project,key,value):
    if key in RANGES:value=lt.number(value,*RANGES[key])
    elif key in ('color','edge'):lt.color(value)
    elif key=='effect' and value not in lt.EFFECTS:raise ValueError('Chọn hiệu ứng')
    elif key=='font' and (not value.strip() or ',' in value):raise ValueError('Chọn phông chữ')
    style=project.setdefault('styles',{}).setdefault('subtitle',{})
    style[key]=value
    if key!='enabled':style['enabled']=True

def edit(row,value):
    value=value.strip()
    if value==row['subtitle']:return False
    row.update(subtitle=value,manual=bool(value or row['dub']),short='')
    row.pop('review',None)
    return True

def frame(project,i,text):
    r=project['rows'][i]
    snapshot={k:deepcopy(project[k]) for k in ('styles','title') if k in project}
    snapshot['rows']=[dict(r,subtitle=text)]
    ms=r['start']+min(110 if lt.resolve(project,'subtitle')['effect']!='Tĩnh' else 450,(r['end']-r['start'])//2)
    return snapshot,ms

def families(root):
    names={x for x in font.families(root) if x and not x.startswith('@') and ',' not in x}
    if lt.FONTDIR.exists():
        try:from fontTools.ttLib import TTFont
        except ImportError:return sorted(names)
        for path in lt.FONTDIR.glob('*'):
            if path.suffix.lower() not in ('.ttf','.otf'):continue
            try:
                with TTFont(path) as f:
                    name=f['name'].getBestFamilyName()
                    if name and ',' not in name:names.add(name)
            except Exception:continue
    return sorted(names)

class Bar:
    def __init__(self,parent,screen,context):
        self.parent=parent
        self.context=context
        self.busy=self.syncing=False
        self.version=0
        self.timer=None
        self.pending=None
        self.jobs=queue.Queue()
        self.note=tk.StringVar(master=parent,value='S2  •  Mở bản dịch để chỉnh')
        self.canvas=tk.Canvas(screen,width=306,height=116,bg='#08090f',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.request())
        ttk.Label(screen,textvariable=self.note,width=36,anchor='center').pack(fill='x')
        self.v={}
        for k,v in lt.default('subtitle').items():
            self.v[k]=(tk.BooleanVar if isinstance(v,bool) else tk.StringVar)(master=parent,value=v)
        style=ttk.Style(parent)
        for cls in ('TCombobox','TSpinbox'):
            style.configure('S2.'+cls,foreground='white',fieldbackground='#2c2c38',insertcolor='white',padding=3)
            style.map('S2.'+cls,foreground=[('readonly','white')],fieldbackground=[('readonly','#2c2c38')])
        top=ttk.Frame(parent)
        low=ttk.Frame(parent)
        top.pack(fill='x',pady=2)
        low.pack(fill='x',pady=2)
        def pack(x):
            x.pack(side='left',padx=3)
            return x
        def spin(row,k,title):
            pack(ttk.Label(row,text=title))
            a,b=RANGES[k]
            box=pack(ttk.Spinbox(row,from_=a,to=b,textvariable=self.v[k],width=5,style='S2.TSpinbox'))
            box.bind('<FocusOut>',lambda e:self.reset_invalid(k))
            box.bind('<Return>',lambda e:self.reset_invalid(k))
        pack(ttk.Checkbutton(top,text='S2 · Bản dịch',variable=self.v['enabled']))
        self.fonts=pack(ttk.Combobox(top,values=families(parent),textvariable=self.v['font'],width=23,state='readonly',style='S2.TCombobox'))
        spin(top,'size','Cỡ')
        for k,label in [('bold','Đậm'),('italic','Nghiêng'),('underline','Gạch chân')]:
            pack(ttk.Checkbutton(top,text=label,variable=self.v[k]))
        pack(ttk.Combobox(top,values=lt.EFFECTS,textvariable=self.v['effect'],width=14,state='readonly',style='S2.TCombobox'))
        self.colors={}
        for k,title in [('color','Màu chữ'),('edge','Màu viền')]:
            self.colors[k]=pack(tk.Button(low,text=title,width=9,relief='flat',command=lambda key=k:self.pick(key)))
        for key,title in [('outline','Viền'),('shadow','Bóng'),('x','X %'),('y','Y %')]:spin(low,key,title)
        pack(ttk.Label(low,text='Tự áp dụng cho toàn bộ S2',foreground='#77dac1'))
        for k,v in self.v.items():v.trace_add('write',lambda *_,key=k:self.changed(key))
        self.poll()
    def pick(self,k):
        c=colorchooser.askcolor(self.v[k].get(),parent=self.parent)[1]
        if c:self.v[k].set(c)
    def repaint(self):
        for k,btn in self.colors.items():
            c=self.v[k].get()
            rgb=[int(c[i:i+2],16) for i in (1,3,5)]
            btn.configure(bg=c,fg='#111111' if sum(a*b for a,b in zip(rgb,(.299,.587,.114)))>135 else 'white')
    def load(self):
        project,_,_,_=self.context()
        self.syncing=True
        try:
            for k,v in lt.resolve(project or {},'subtitle').items():
                if k in self.v:self.v[k].set(v)
            self.repaint()
        finally:self.syncing=False
        self.request()
    def reset_invalid(self,key):
        try:lt.number(self.v[key].get(),*RANGES[key])
        except ValueError:self.load()
    def changed(self,key):
        if self.syncing:return
        p,i,_,_=self.context()
        if p is None or i is None:
            self.load()
            return
        try:change(p,key,self.v[key].get())
        except ValueError:
            self.note.set('Ngoài khoảng %s–%s'%RANGES[key] if key in RANGES else 'Giá trị không hợp lệ')
            return
        if key!='enabled' and not self.v['enabled'].get():
            self.syncing=True
            self.v['enabled'].set(True)
            self.syncing=False
        self.repaint()
        self.request()
    def request(self):
        self.version+=1
        self.pending=None
        if self.timer:self.parent.after_cancel(self.timer)
        self.timer=self.parent.after(150,self.prepare)
    def prepare(self):
        self.timer=None
        p,i,video,text=self.context()
        if p is None or i is None:return
        snapshot,ms=frame(p,i,text)
        size=(max(40,self.canvas.winfo_width()),max(40,self.canvas.winfo_height()))
        label='Câu '+str(p['rows'][i]['id'])+'  ·  '
        if not self.v['enabled'].get():label+='S2 đang ẩn'
        elif not text.strip():label+='Chưa có bản dịch'
        else:label+=self.v['font'].get()+'  /  '+self.v['size'].get()
        self.pending=(self.version,snapshot,video,ms,size,label)
        self.launch()
    def launch(self):
        if self.busy or not self.pending:return
        version,p,video,ms,size,label=self.pending
        self.pending=None
        self.busy=True
        def render():
            try:self.jobs.put((version,lt.preview(p,video,ms,size),label))
            except Exception as exc:self.jobs.put((version,None,str(exc)))
        threading.Thread(target=render,daemon=True).start()
    def poll(self):
        try:
            version,data,label=self.jobs.get_nowait()
        except queue.Empty:pass
        else:
            self.busy=False
            if version==self.version:
                self.canvas.delete('all')
                if data:
                    self.image=tk.PhotoImage(master=self.canvas,data=base64.b64encode(data).decode(),format='png')
                    self.canvas.create_image(self.canvas.winfo_width()//2,self.canvas.winfo_height()//2,image=self.image)
                    self.note.set(label)
                else:
                    self.note.set('Kiểm tra FFmpeg / libass')
                    self.canvas.create_text(10,10,anchor='nw',text=label[:130],fill='white',width=275)
            self.launch()
        self.parent.after(60,self.poll)
