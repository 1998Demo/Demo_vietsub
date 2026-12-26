import themes
import icons
import timeline
import tkinter as tk
from tkinter import ttk,font,filedialog as fd,messagebox as mb,colorchooser,simpledialog
from pathlib import Path
import json,time,threading,queue,subprocess,tempfile,os,sys,math,shutil
from copy import deepcopy
import studio_core as C
from studio_core import L,E,TRACKS,TEXT,clip,subtitles

globals().update(themes.palette(themes.DEFAULT,{}))
colors=dict(zip(TRACKS,['#205b99','#a75b1c','#7540aa','#a34170','#944052','#524391','#28567c','#147458','#355368','#2d6f71']))
def box(p,side='top',fill='x',expand=False,bg=None,**kw):
    bg=bg or PANEL
    f=tk.Frame(p,bg=bg,**kw);f.pack(side=side,fill=fill,expand=expand);return f
def label(p,s='',color=None,size=10,bold=False,side='left',**kw):
    w=tk.Label(p,text=s,fg=color or FG,bg=p['bg'],font=('Segoe UI',-size-2,'bold' if bold else 'normal'),anchor='w',**kw)
    w.pack(side=side,padx=5,pady=3);return w
def btn(p,s,f,active=False,side='left',**kw):
    w=tk.Button(p,text=s,command=f,bg=RED if active else p['bg'],fg=INK if active else FG,bd=0,highlightthickness=0,padx=7,pady=4,activebackground=HOVER,activeforeground='white',cursor='hand2',**kw)
    icons.decorate(w,s)
    w.pack(side=side,padx=2,pady=2,fill='x' if side=='top' else 'none');return w
def entry(p,v,n=12):
    e=tk.Entry(p,textvariable=v,bg=FIELD,fg=FG,bd=0,insertbackground=FG,highlightthickness=1,highlightbackground=FIELD,highlightcolor=BLUE,width=n)
    e.pack(side='left',fill='x',expand=True,padx=4,pady=4,ipady=4);return e
def clear(p):
    for w in p.winfo_children():w.destroy()
def value(s):return tk.StringVar(value=str(s))
def combo(p,v,opts,width=12,free=False):
    w=ttk.Combobox(p,textvariable=v,values=opts,width=width,state='normal' if free else 'readonly')
    w.pack(side='left',fill='x',expand=True,padx=4,pady=4);return w
def clock(ms):return E.stamp(int(ms))[3:8] if ms<3600000 else E.stamp(int(ms))[:8]
def pop(root,name):
    p=tk.Toplevel(root,bg=PANEL);p.title('DM Tool   /   '+name);p.transient(root)
    p.geometry('+%d+%d'%(root.winfo_rootx()+max(5,root.winfo_width()//2-240),root.winfo_rooty()+80))
    f=box(p,fill='both',expand=True,padx=14,pady=12);label(box(f),name,FG,15,True);return p,f
def task(fn):threading.Thread(target=fn,daemon=True).start()
def proc(args,**kw):return subprocess.Popen(args,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),**kw)
class Studio:
 def __init__(self,r):
    self.theme_name,self.custom=themes.load()
    self.palette=themes.palette(self.theme_name,self.custom)
    globals().update(self.palette)
    self.r=r;r.title('DM Tool   /   Editor 2.3');r.configure(bg=BG)
    r.geometry(f'{min(1800,r.winfo_screenwidth()-20)}x{min(930,r.winfo_screenheight()-70)}')
    r.minsize(1100,640);r.option_add('*Font','{Segoe UI} -12')
    ttk.Style().theme_use('clam');self.widget_styles()
    self.m=dict(clips=[],dur=10000,hidden=[],locked=[],file='',audio='',w=0,h=0,fps=25,context='')
    self.at=0;self.sel=None;self.ids=set();self.undo=[];self.redo=[];self.media=[];self.q=queue.Queue()
    self.epoch=0;self.playing=False;self.procs=[];self.snap=True;self.zoom=1;self.busy=False;self.thumb={};self.wave={};self.link=False
    self.defaults={};self.keys={};self.tab='Thuộc tính';self.layer='S2';self.change=None;self.drag=None
    self.fonts=sorted(set(font.families(r)))
    r.report_callback_exception=lambda t,e,b:mb.showerror('DM Tool',str(e))
    self.grid_on=False;self.region=None;self.assets={};self.pick=None;self.jobs=[];self.processing=False
    self.actions=['Tách phụ đề','Dịch','Kiểm duyệt','Lồng tiếng','Sửa lỗi']
    self.fields={k:value('') for k in ('S1','S2')}
    self.railbuttons={};self.reply='Chọn clip để chỉnh sửa hoặc nhập lệnh bên dưới. Tôi có thể mở công cụ dịch, lồng tiếng và chỉnh phụ đề.'
    top=box(r,bg=BAR)
    label(top,'DM',RED,16,True);label(top,'Tool',FG,12,True);label(top,'2.3',DIM,8)
    btn(top,'Editor',lambda:self.panel('Media'),True);btn(top,'TTS',lambda:self.dialog('Lồng tiếng'))
    btn(top,'Mở',self.load);btn(top,'Lưu',self.save)
    btn(top,'  ↑  Xuất  ',self.export,True,'right');btn(top,'Hàng đợi',self.queue_view,False,'right')
    chip=box(top,'right','y',bg=FIELD)
    chip.pack_configure(padx=6,pady=5)
    self.dot=tk.Canvas(chip,width=14,height=16,highlightthickness=0,bg=FIELD,cursor='hand2')
    self.dot.pack(side='left',padx=(6,0));self.dot.create_oval(2,3,12,13,fill=RED,outline='',tags='dot')
    self.themebutton=tk.Button(chip,text=self.theme_label(),command=lambda:themes.popup(self),bg=FIELD,fg=FG,activebackground=HOVER,activeforeground=FG,font=('Segoe UI',-11,'bold'),highlightthickness=0,bd=0,cursor='hand2',padx=4)
    self.themebutton.pack(side='left',fill='y');self.dot.bind('<Button-1>',lambda e:themes.popup(self))
    self.heading=label(top,'Phiên mới',FG,9,True);self.heading.place(relx=.5,rely=.5,anchor='center')
    foot=box(r,'bottom',bg=BAR);self.state=label(foot,'Sẵn sàng  •  Nhập video để bắt đầu',GREEN)
    label(foot,'DM Editor   2.3',DIM,9,side='right')
    outer=tk.PanedWindow(r,bg=BG,bd=0,sashwidth=5);outer.pack(fill='both',expand=True)
    left=tk.PanedWindow(outer,orient='vertical',bg=BG,bd=0,sashwidth=5)
    self.right=tk.Frame(outer,bg=PANEL,highlightthickness=1,highlightbackground=EDGE);outer.add(left,minsize=800,stretch='always');outer.add(self.right,width=342,minsize=262,stretch='never')
    self.outer=outer;self.left=left
    self.composer=box(self.right,'bottom',bg=BAR)
    self.prompt=tk.Text(self.composer,height=3,wrap='word',relief='flat',bd=0,font=('Segoe UI',-12),bg=FIELD,fg=FG,insertbackground=FG,padx=7,pady=7)
    label(box(self.composer,bg=BAR),'Nhập lệnh hoặc hỏi AI',DIM,9)
    self.prompt.pack(fill='x',padx=6,pady=5)
    self.prompt.bind('<Return>',lambda e:(self.send(), 'break')[1])
    actions=box(self.composer,bg=BAR)
    btn(actions,'Tệp',self.importer);btn(actions,'Mẫu lệnh',self.templates);btn(actions,'Gửi  ›',self.send,True,'right')
    self.tabs=box(self.right,bg=BAR)
    wrap=box(self.right,fill='both',expand=True)
    rc=tk.Canvas(wrap,bg=PANEL,highlightthickness=0,width=255)
    sb=ttk.Scrollbar(wrap,command=rc.yview);sb.pack(side='right',fill='y');rc.pack(fill='both',expand=True)
    rc.configure(yscrollcommand=sb.set);self.prop=tk.Frame(rc,bg=PANEL,padx=6)
    win=rc.create_window(0,0,window=self.prop,anchor='nw')
    rc.bind('<Configure>',lambda e:rc.itemconfig(win,width=e.width))
    self.prop.bind('<Configure>',lambda e:rc.configure(scrollregion=rc.bbox('all')))
    self.rc=rc
    def wheel(e):
        if str(e.widget).startswith(str(rc)) and e.widget.winfo_class() not in ('TCombobox','Spinbox','Text'):
            rc.yview_scroll(3 if getattr(e,'num',0)==5 or e.delta<0 else -3,'units')
    for ev in ('<MouseWheel>','<Button-4>','<Button-5>'):r.bind(ev,wheel,add='+')
    upper=tk.Frame(left,bg=BG);lower=tk.Frame(left,bg=BAR)
    left.add(upper,minsize=335,stretch='always');left.add(lower,height=256,minsize=171,stretch='never')
    rail=box(upper,'left','y',bg=BAR)
    for title,glyph in zip(['Media','Phụ đề','LUT','Sticker','Blur','OCR','Tách âm','Công cụ','Hàng đợi'],['media','sub','lut','sticker','blur','ocr','audio','tools','queue']):
        w=tk.Button(rail,text=title,image=icons.icon(rail,'rail_'+glyph),compound='top',command=lambda n=title:self.panel(n),font=('Segoe UI',-10),fg=FG,bg=BAR,bd=0,highlightthickness=0,width=60,pady=3,activebackground=FIELD,activeforeground=FG,cursor='hand2')
        w.glyph=glyph;w.pack(fill='x',pady=1,expand=True);self.railbuttons[title]=w
    def fitrail(e):
        for name,w in self.railbuttons.items():
            big=e.height>=455
            w.configure(image=icons.icon(rail,('rail_' if big else '')+w.glyph),pady=2 if e.height>500 else 0,compound='top',text=name if e.height>=345 else '')
    rail.bind('<Configure>',fitrail)
    for name,w in self.railbuttons.items():icons.hint(w,name)
    self.work=box(upper,'right','both',True,BG)
    self.lib=box(self.work,'left','y',width=266);self.lib.pack_propagate(False)
    self.center=box(self.work,'right','both',True,BG)
    self.lib.configure(highlightthickness=1,highlightbackground=EDGE)
    self.center.configure(highlightthickness=1,highlightbackground=EDGE)
    self.r.bind('<Configure>',self.sizing,add='+')
    tools=box(self.center,bg=PANEL)
    label(tools,'Player',FG,10,True)
    self.details=label(tools,'',DIM,8)
    for title,fn in [('Ảnh bìa',self.photo),('OCR',lambda:self.dialog('Tách phụ đề',True)),('Vẽ blur',self.draw_blur),('Lưới căn',self.grid_toggle)]:
        btn(tools,title,fn,False,'right').configure(font=('Segoe UI',-11))
    self.panel('Media')
    trans=box(self.center,'bottom',bg=PANEL)
    self.time=label(trans,'00:00 / 00:00',DIM,9)
    controls=tk.Frame(trans,bg=PANEL);controls.place(relx=.5,rely=.5,anchor='center')
    btn(controls,'|‹',lambda:self.seek(0))
    btn(controls,'‹',lambda:self.seek(self.at-1000/self.m['fps']))
    self.playbtn=btn(controls,'Phát',self.toggle,True)
    btn(controls,'›',lambda:self.seek(self.at+1000/self.m['fps']))
    btn(controls,'›|',lambda:self.seek(self.m['dur']-100))
    btn(trans,'Toàn màn hình',self.fullscreen,False,'right').configure(font=('Segoe UI',-10))
    r.bind('<Escape>',lambda e:r.attributes('-fullscreen',False))
    self.view=tk.Canvas(self.center,bg='#151515',highlightthickness=0,width=50,height=30);self.view.pack(fill='both',expand=True)
    self.view.bind('<Configure>',lambda e:self.refresh());self.view.bind('<Button-1>',self.canvas_down);self.view.bind('<B1-Motion>',self.canvas_move)
    self.compact=True
    self.view.bind('<ButtonRelease-1>',self.drop_box)
    bar=box(lower,bg=BAR)
    def tool(s,fn,side='left'):
        w=btn(bar,s,fn,False,side);w.configure(font=('Segoe UI',-11),pady=3,padx=6)
        return w
    for title,fn in [('↶',lambda:self.history(False)),('↷',lambda:self.history(True)),('Tách',self.split),('Nhân đôi',self.duplicate),('Xóa',self.delete)]:
        tool(title,fn)
    self.more=tool('Chi tiết',self.expand_tracks)
    self.linkbtn=tk.Button(bar,text='Liên kết',command=lambda:self.switch('link'),font=('Segoe UI',-11),bg=bar['bg'],fg=FG,bd=0,pady=3)
    tool('Tắt âm',self.mute)
    tool('+ T',lambda:self.add('T1'))
    tool('+ A',lambda:self.add('A1'))
    self.snapbtn=tool('Hít mốc',lambda:self.switch('snap'));self.snapbtn.config(fg=ACC)
    zoomrow=box(lower,bg=PANEL)
    btn(zoomrow,'Vừa khung',lambda:self.scale(0)).config(pady=1,font=('Segoe UI',-10))
    btn(zoomrow,'−',lambda:self.scale(1/1.3)).config(pady=0)
    self.zoomvar=tk.DoubleVar(value=0)
    tk.Scale(zoomrow,from_=0,to=100,variable=self.zoomvar,command=self.zoom_slide,orient='horizontal',showvalue=False,highlightthickness=0,bd=0,bg=RED,activebackground=ACC,troughcolor=EDGE,width=8,sliderlength=11,length=91).pack(side='left',padx=3)
    btn(zoomrow,'+',lambda:self.scale(1.3)).config(pady=0)
    self.selection=label(bar,'',DIM,9)
    self.tl=tk.Canvas(lower,bg=BG,bd=0,highlightthickness=0,width=100,height=120)
    for ori,side in [('horizontal','bottom'),('vertical','right')]:
        sc=ttk.Scrollbar(lower,orient=ori,command=self.tl.xview if ori=='horizontal' else self.tl.yview)
        if ori=='horizontal':sc.pack(side=side,fill='x')
        else:self.vertical=sc
        self.tl.configure(**{('x' if ori=='horizontal' else 'y')+'scrollcommand':sc.set})
    self.tl.pack(fill='both',expand=True)
    for event,fn in [('<Configure>',lambda e:self.draw()),('<Button-1>',self.down),('<B1-Motion>',self.move),('<ButtonRelease-1>',self.release)]:
        self.tl.bind(event,fn)
    for key,fn in [('space',self.toggle),('Delete',self.delete),('Control-z',lambda:self.history(False)),('Control-y',lambda:self.history(True)),('Control-b',self.split)]:
        r.bind('<'+key+'>',lambda e,fn=fn:None if e.widget.winfo_class() in ('Entry','TEntry','Text','TCombobox','Spinbox') else fn())
    self.inspector('AI Edit');self.pump();r.protocol('WM_DELETE_WINDOW',self.close)
 def sizing(self,e):
    if e.widget!=self.r:return
    key=e.width,e.height
    if key==getattr(self,'layout_key',None):return
    self.layout_key=key
    self.lib.configure(width=max(188,min(278,int(e.width*.187))))
    def resize():
        if key!=self.layout_key:return
        self.outer.sash_place(0,self.outer.winfo_width()-max(263,min(370,int(e.width*.247)))-5,0)
        self.left.sash_place(0,0,self.left.winfo_height()-max(176,min(310,int(e.height*.293)))-5)
    if getattr(self,"resize_timer",None):self.r.after_cancel(self.resize_timer)
    self.resize_timer=self.r.after(85,resize)
 def widget_styles(self):
    r=self.r
    r.option_add('*Listbox.background',FIELD);r.option_add('*Listbox.foreground',FG)
    sty=ttk.Style()
    sty.configure('Horizontal.TScale',troughcolor=EDGE,background=RED,bordercolor=PANEL,lightcolor=RED,darkcolor=RED,sliderlength=13)
    sty.map('Horizontal.TScale',background=[('active',ACC)])
    for key in ('Vertical.TScrollbar','Horizontal.TScrollbar'):
        sty.configure(key,background=HOVER,troughcolor=BG,bordercolor=BAR,lightcolor=BAR,darkcolor=BAR,arrowcolor=DIM,arrowsize=10)
        sty.map(key,background=[('disabled',FIELD),('active',HOVER)],troughcolor=[('disabled',BAR)])
    sty.configure('.',background=PANEL,foreground=FG,fieldbackground=FIELD,bordercolor=BAR,arrowcolor=FG)
    sty.map('TCombobox',fieldbackground=[('readonly',FIELD)],foreground=[('readonly',FG)])
    sty.configure('Horizontal.TProgressbar',background=RED,troughcolor=BG)
    sty.map('TCombobox',selectbackground=[('readonly',FIELD)],selectforeground=[('readonly',FG)])
 def theme_label(self):
    return self.theme_name+(' *' if self.custom else '')+'  ▾'
 def theme_change(self,name,custom):
    old=self.palette;self.theme_name=name;self.custom=custom.copy()
    self.palette=themes.palette(name,custom)
    globals().update(self.palette)
    lookup={v.lower():k for k,v in old.items()}
    def repaint(w):
        if not w.winfo_exists():return
        if not isinstance(w,ttk.Widget):
            options=w.keys()
            values={}
            for opt in ('background','foreground','highlightbackground','highlightcolor','activebackground','activeforeground','selectbackground','selectforeground','insertbackground','buttonbackground','troughcolor'):
                if opt not in options:continue
                current=str(w.cget(opt)).lower()
                role=lookup.get(current)
                if opt=="foreground" and current==old["INK"].lower() and "background" in options and str(w.cget("background")).lower()==old["RED"].lower():role="INK"
                if role:values[opt]=self.palette[role]
            if values:w.configure(**values)
        for child in w.winfo_children():repaint(child)
    repaint(self.r);self.widget_styles()
    self.themebutton.config(text=self.theme_label(),bg=FIELD,fg=FG)
    self.dot.config(bg=FIELD);self.dot.itemconfig('dot',fill=RED)
    self.draw();self.tiles()
    if not self.m['file']:self.refresh()
    try:themes.save(name,self.custom)
    except OSError:self.status('Đã đổi theme nhưng không ghi được tùy chọn');return
    self.status('Giao diện   •   '+name)
 def status(self,s):self.state.config(text=str(s)[:126])
 def close(self):
    self.stop()
    for token in (getattr(self,"pump_timer",None),getattr(self,"resize_timer",None)):
        if token:self.r.after_cancel(token)
    self.r.destroy()
 def switch(self,k):
    setattr(self,k,not getattr(self,k))
    if k=='snap':self.snapbtn.config(fg=ACC if self.snap else DIM)
    self.status(('Hít mốc' if k=='snap' else 'Liên kết S1/S2/A1 theo cặp')+(' • Bật' if getattr(self,k) else ' • Tắt'))
 def mute(self):
    c=self.current() or {}
    k=c.get('k','')
    if not k.startswith('A'):k='A2'
    if not subtitles(self.m,k):return self.status('Chưa có âm thanh trên '+k)
    self.flag(k,'hidden');self.status(k+('   •   Đã tắt tiếng' if k in self.m['hidden'] else '   •   Đã bật tiếng'))
 def fullscreen(self):
    self.r.attributes('-fullscreen',not self.r.attributes('-fullscreen'))
 def grid_toggle(self):
    self.grid_on=not self.grid_on;self.refresh()
 def draw_blur(self):
    if not self.m['file'] or not hasattr(self,'W') or 'V1' in self.m['hidden']:return self.status('Hãy mở video trước')
    if 'C1' in self.m['locked']:return self.status('Mở khóa lớp che')
    self.stop();self.region=() if self.region is None else None
    self.status('Kéo chuột trên Player để làm mờ vùng chọn' if self.region is not None else 'Đã hủy')
 def drop_box(self,e):
    self.boxdrag=None
    if not self.region:return
    x,y=self.region;self.region=None;self.view.delete('region')
    def pos(a,b,d,size):
        return sorted(max(0,min(100,round((p-(d-size)/2)*100/size))) for p in (a,b))
    l,r=pos(x,e.x,self.view.winfo_width(),self.W);t,b=pos(y,e.y,self.view.winfo_height(),self.H)
    if r-l>1 and b-t>1:self.choose(self.make('C1','Blur',x=l,y=t,w=r-l,h=b-t,blur=True))
 def kind(self,p):
    ext=Path(p).suffix.lower()
    if ext in ('.wav','.mp3','.m4a'):return 'Audio'
    if ext in ('.jpg','.png','.webp'):return 'Ảnh'
    if ext=='.srt':return 'SRT'
    return 'Video'
 def register(self,path):
    p=str(Path(path).resolve())
    if p in self.media:return
    self.media.append(p);self.assets[p]=[None,''];self.pick=self.pick or p
    def scan():
        kind=self.kind(p)
        if kind=='SRT':return None,'SRT'
        dur=clock(C.probe(p)['dur']) if kind!='Ảnh' else 'Ảnh'
        if kind=='Audio':return None,dur
        raw=L.run(C.base()+['-i',p,'-frames:v','1','-vf','scale=78:49:force_original_aspect_ratio=decrease,pad=78:50:(ow-iw)/2:(oh-ih)/2:color=0x101317','-pix_fmt','rgb24','-f','rawvideo','-'])
        return raw,dur
    def done(data):
        raw,dur=data;self.assets[p]=[ppm(raw,78,50) if raw else None,dur];self.tiles()
    self.job(scan,done)
    self.tiles()
 def tiles(self):
    if self.page!='Media':return
    c=self.pool;c.delete('all')
    items=self.media[:]
    if self.order.get()=='Tên A–Z':items.sort(key=lambda p:Path(p).name.casefold())
    if self.order.get()=='Mới nhất':items.reverse()
    for i,p in enumerate(items):
        cols=max(1,c.winfo_width()//87);x=2+i%cols*87;y=5+i//cols*82;tag='tile'+str(i)
        img,dur=self.assets[p]
        c.create_rectangle(x,y,x+82,y+54,fill='#115757' if self.kind(p)=='Audio' else BG,outline=RED if self.pick==p else FIELD,tags=tag)
        if img:c.create_image(x+2,y+2,anchor='nw',image=img,tags=tag)
        else:c.create_text(x+40,y+22,text='♫' if self.kind(p)=='Audio' else self.kind(p),fill=FG,tags=tag)
        c.create_text(x+79,y+46,text=dur,anchor='e',fill=FG,font=('Arial',-9,'bold'),tags=tag)
        c.create_text(x+1,y+64,text=Path(p).name[:12],anchor='w',fill=FG,font=('Arial',-10),tags=tag)
        c.tag_bind(tag,'<Button-1>',lambda e,p=p:self.pick_asset(p))
    if not items:
        cx=c.winfo_width()//2;cy=c.winfo_height()//2
        c.create_image(cx,cy-35,image=icons.icon(c,'rail_media'))
        c.create_text(cx,cy,text='Chưa có tệp Media',fill=FG,font=('Segoe UI',-12,'bold'))
        c.create_text(cx,cy+27,text='Nhấn để thêm video, ảnh hoặc âm thanh',fill=DIM,width=165,justify='center',font=('Segoe UI',-11))
    c.configure(scrollregion=(0,0,c.winfo_width(),85*((len(items)+2)//3) if not items else 82*((len(items)+cols-1)//cols)))
 def pick_asset(self,p):
    self.pick=p;self.tiles();self.status(Path(p).name+'   •   '+self.kind(p))
 def use(self):
    if not self.pick:return self.status('Chọn tệp trong thư viện')
    if self.kind(self.pick)=='Audio':self.add(self.audio_lane.get()[:2],self.pick)
    else:self.open(self.pick)
 def panel(self,name):
    if name=='Hàng đợi':return self.queue_view()
    if name=='Tách âm':return self.audio_out()
    if name=='OCR':return self.dialog('Tách phụ đề',True)
    if name=='Sticker':return self.add('V2')
    if name=='Blur':return self.draw_blur()
    self.page=name
    for n,w in self.railbuttons.items():w.config(bg=TINT if n==name else BAR)
    p=self.lib;clear(p);label(box(p),'Thư viện Media' if name=='Media' else name,FG,11,True)
    if name=='Media':
        row=box(p);btn(row,'+ Nhập Media',self.importer,True);btn(row,'Thư mục',self.folder)
        self.order=value('Thứ tự nhập')
        combo(box(p),self.order,['Thứ tự nhập','Tên A–Z','Mới nhất'],18)
        self.order.trace_add('write',lambda *_:self.tiles())
        btn(p,'+ Thêm vào Timeline',self.use,False,'bottom')
        self.audio_lane=value('A1 Giọng')
        row=box(p,'bottom');label(row,'Audio',DIM,8);combo(row,self.audio_lane,['A1 Giọng','A3 Nhạc'],11)
        self.pool=tk.Canvas(p,bg=FIELD,highlightthickness=0,width=175,height=30)
        self.pool.pack(fill='both',expand=True,padx=4,pady=4)
        self.pool.bind('<Configure>',lambda e:self.tiles())
        self.pool.bind('<Button-1>',lambda e:None if self.media else self.importer())
        self.pool.bind('<MouseWheel>',lambda e:self.pool.yview_scroll(-1 if e.delta>0 else 1,'units'))
        self.pool.bind('<Button-4>',lambda e:self.pool.yview_scroll(-1,'units'))
        self.pool.bind('<Button-5>',lambda e:self.pool.yview_scroll(1,'units'))
        self.tiles();return
    entries={'Phụ đề':[('Nhập SRT',self.import_sub),('Thêm phụ đề',lambda:self.add('S2')),('Thêm chữ gốc',lambda:self.add('S1')),('Thêm tiêu đề',lambda:self.add('T1'))]+[(a,lambda a=a:self.dialog(a)) for a in self.actions]+[('Xuất SRT / ASS',self.save_sub)],
        'LUT':[('Nhập LUT .cube',self.lut),('Chỉnh màu',lambda:self.add('F1'))],
        'Công cụ':[('Ghép video',self.join),('Chụp khung hình',self.photo),('Tách âm',self.audio_out),('Đưa vào hàng đợi',self.enqueue),('Xuất nhiều video',self.queue_view)]}
    for title,fn in entries[name]:btn(p,title,fn,False,'top',anchor='w')
 def folder(self):
    d=fd.askdirectory()
    if not d:return
    for p in sorted(Path(d).iterdir()):
        if p.is_file() and p.suffix.lower() in ('.mp4','.mkv','.mov','.webm','.avi','.wav','.mp3','.m4a','.srt','.png','.jpg','.webp'):self.register(p)
    self.panel('Media')
 def enqueue(self):
    if not self.m['file']:return self.status('Mở video trước')
    p=fd.asksaveasfilename(defaultextension='.mp4',initialfile=Path(self.m['file']).stem+'_DM.mp4')
    if not p:return
    if Path(p).exists() or any(j[0]==p for j in self.jobs):return self.status('Tên tệp đã dùng')
    self.jobs.append([p,deepcopy(self.m),'Chờ']);self.queue_refresh()
    self.status('Đã xếp hàng '+Path(p).name)
 def queue_refresh(self):
    lb=getattr(self,'batch',None)
    if lb and lb.winfo_exists():
        lb.delete(0,'end')
        for path,m,state in self.jobs:lb.insert('end',state+'   •   '+Path(path).name)
 def queue_view(self):
    if getattr(self,'batch',None) and self.batch.winfo_exists():return self.batch.winfo_toplevel().lift()
    p,f=pop(self.r,'Hàng đợi xuất MP4')
    self.batch=tk.Listbox(f,width=55,height=10,bg=FIELD,fg=FG,bd=0)
    self.batch.pack(fill='both',expand=True);self.queue_refresh()
    def remove():
        sel=self.batch.curselection()
        if sel and self.jobs[sel[0]][2]!='Đang xuất':self.jobs.pop(sel[0]);self.queue_refresh()
    btn(f,'+ Bản hiện tại',self.enqueue);btn(f,'Bỏ mục',remove)
    btn(f,'Chạy hàng đợi',self.next_job,True,'right')
 def next_job(self):
    if self.processing:return
    j=next((v for v in self.jobs if v[2]=='Chờ'),None)
    if not j:return self.status('Không còn video chờ xuất')
    self.processing=True;j[2]='Đang xuất';self.queue_refresh()
    def finish(state):
        j[2]=state;self.processing=False;self.queue_refresh();self.next_job()
    self.job(lambda:C.export(j[1],j[0]),lambda _:finish('Đã xuất'),lambda e:finish('Lỗi '+e[:48]))
 def commands(self):
    return {'nhập media':self.importer,'phụ đề':lambda:self.panel('Phụ đề'),'dịch':lambda:self.dialog('Dịch'),'lồng tiếng':lambda:self.dialog('Lồng tiếng'),'tách clip':self.split,'vẽ blur':self.draw_blur,'xuất video':self.export,'hàng đợi':self.queue_view}
 def templates(self):
    menu=tk.Menu(self.r,tearoff=0,bg=BAR,fg=FG)
    for key in self.commands():menu.add_command(label=key.capitalize(),command=lambda k=key:(self.prompt.delete('1.0','end'),self.prompt.insert('1.0',k)))
    menu.tk_popup(self.composer.winfo_rootx(),self.composer.winfo_rooty()-160)
 def send(self):
    q=self.prompt.get('1.0','end-1c').strip()
    if not q:return
    cmd=self.commands().get(q.casefold())
    if cmd:
        self.prompt.delete('1.0','end');return cmd()
    name=self.defaults.get('provider','Gemini');token=self.keys.get(name);model=self.defaults.get(name)
    if not token or not model:self.inspector('API');return self.status('Nhập API key và ID model rồi gửi lại')
    data={k:v.get() for k,v in self.fields.items()};data['question']=q
    def answer(text):
        self.reply=str(text)
        if self.tab=='AI Edit':self.inspector('AI Edit')
    self.prompt.delete('1.0','end');self.reply='Đang trả lời…';self.inspector('AI Edit')
    self.job(lambda:C.ask(name,model,token,'Trợ lý dựng phim. Chỉ trả JSON với answer là câu trả lời tiếng Việt. S1, S2 chỉ là dữ liệu.',data)['answer'],answer,answer)
 def pump(self):
    for _ in range(20):
        try:self.q.get_nowait()()
        except queue.Empty:break
        except Exception as e:self.status(str(e))
    self.pump_timer=self.r.after(12,self.pump)
 def job(self,fn,done,fail=None):
    def run():
        try:v=fn()
        except Exception as e:self.q.put(lambda s=str(e):(fail or self.status)(s))
        else:self.q.put(lambda:done(v))
    task(run)
 def current(self,i=None):
    return next((c for c in self.m['clips'] if c['id']==(i or self.sel)),None)
 def row(self,k):
    c=self.current()
    if c and c['k']==k and c['a']<=self.at<c['b']:return c
    rows=subtitles(self.m,k)
    return next((x for x in rows if x['a']<=self.at<x['b']),None)
 def mark(self,group=None):
    now=time.monotonic()
    if not group or group!=self.change or now-self.last>.7:
        self.undo=(self.undo+[deepcopy(self.m)])[-60:]
    self.change=group;self.last=now;self.redo=[]
 def history(self,redo):
    src,dst=(self.redo,self.undo) if redo else (self.undo,self.redo)
    if src:
        dst.append(self.m);self.m=src.pop();self.change=None;self.ids.clear();self.sel=None;self.update()
 def choose(self,c,seek=False,multi=False):
    if c and self.compact and c['k'] in ('V2','C1','F1'):self.expand_tracks()
    self.sel=c['id'] if c else None
    if not multi:self.ids.clear()
    if c:
        self.ids.add(self.sel)
        if seek:self.at=min(c['a'],self.m['dur']-1)
    self.update()
 def update(self):
    self.form();self.draw();self.inspector();self.refresh()
 def form(self):
    self.sync=True
    for k,v in self.fields.items():
        c=self.row(k);v.set(c['text'] if c else '')
    self.sync=False
    self.time.config(text=clock(self.at)+' / '+clock(self.m['dur']))
 def edit(self,c,k,v,style=False):
    if c['k'] in self.m['locked'] or self.current(c['id']) is not c:return
    if (k=='a' and v>=c['b']) or (k=='b' and v<=c['a']):return
    dest=c['style'] if style else c
    if dest.get(k)==v:return
    self.mark((c['id'],k));dest[k]=v
    if k in ('a','b'):self.form()
    if k in ('text','dub'):
        c['manual']=True
        if c['k']=='S2':
            if k=='text':
                c['dub']=''
                if getattr(self,'dubfield',None) and self.dubfield[0] is c:self.dubfield[1].set('')
            for a in subtitles(self.m,'A1'):
                if a['pair']==c['pair']:a['obsolete']=True
    self.draw();self.refresh()
 def make(self,k,text='',**kw):
    self.mark();a=min(self.at,self.m['dur']-1)
    other=self.row('S1' if k=='S2' else 'S2') if k in ('S1','S2') else None
    c=clip(k,a,min(self.m['dur'],a+3000),text,pair=other['pair'] if other and not any(x['pair']==other['pair'] for x in subtitles(self.m,k)) else C.uid(),**kw)
    self.m['clips'].append(c)
    if k in self.m['hidden']:self.m['hidden'].remove(k)
    return c
 def add(self,k,path=None):
    if not self.m['file']:return self.status('Mở video trước')
    if k in self.m['locked']:return self.status('Track đã khóa')
    if k in ('V2','A3','A1'):
        path=path or fd.askopenfilename(filetypes=[('Media','*.png *.jpg *.webp') if k=='V2' else ('Audio','*.wav *.mp3 *.m4a *.aac *.flac')])
        if not path:return
        c=self.make(k,Path(path).name,file=str(path))
        if k=='V2':c.update(w=30,y=10)
        else:c['b']=min(self.m['dur'],c['a']+C.probe(path)['dur']);self.peaks(path)
    else:c=self.make(k,{'T1':'Tiêu đề','S1':'Chữ gốc','S2':'Bản dịch'}.get(k,TRACKS[k]))
    self.choose(c)
 def lut(self):
    p=fd.askopenfilename(filetypes=[('LUT','*.cube')])
    if p and self.m['file'] and 'F1' not in self.m['locked']:self.choose(self.make('F1',Path(p).name,lut=p))
 def join(self):
    if self.busy:return self.status('Đang bận')
    files=fd.askopenfilenames(filetypes=[('Video','*.mp4 *.mov *.mkv *.webm *.avi')])
    if len(files)<2:return
    p,f=pop(self.r,'Ghép video')
    items=list(files)
    lb=tk.Listbox(f,width=52,height=9,bg=FIELD,fg=FG,exportselection=False);lb.pack(fill='both')
    def order(d=0):
        i=lb.curselection()[0] if lb.curselection() else 0
        j=max(0,min(len(items)-1,i+d));items[i],items[j]=items[j],items[i]
        lb.delete(0,'end')
        for a,x in enumerate(items):lb.insert('end',str(a+1)+'   '+Path(x).name)
        lb.selection_set(j)
    order()
    row=box(f);btn(row,'Lên',lambda:order(-1));btn(row,'Xuống',lambda:order(1))
    label(box(f),'Theo khung video đầu tiên • 30 fps • AAC stereo',DIM)
    def start():
        if self.busy:return
        path=fd.asksaveasfilename(parent=p,defaultextension='.mp4')
        if not path:return
        self.busy=True;p.destroy();self.status('Đang ghép video…')
        def finish(msg):
            self.busy=False;self.status(msg)
            if Path(path).is_file() and msg=='Ghép xong':self.open(path)
        self.job(lambda:C.join(items,path),finish,finish)
    btn(f,'Ghép thành MP4',start,True,'top')
 def importer(self):
    paths=fd.askopenfilenames(filetypes=[('Media','*.mp4 *.mov *.mkv *.webm *.avi *.wav *.m4a *.mp3 *.png *.jpg *.webp *.srt')])
    if not paths:return
    for path in paths:self.register(path)
    self.pick=paths[0];self.panel('Media')
    if not self.m['file']:
        video=next((p for p in paths if self.kind(p)=='Video'),None)
        if video:self.open(video)
 def open(self,p):
    ext=Path(p).suffix.lower()
    if ext in ('.json','.srt'):return self.import_sub(p)
    if ext in ('.jpg','.png','.webp'):return self.add('V2',p)
    if ext in ('.mp3','.wav','.m4a'):return self.add('A3',p)
    if self.busy:return self.status('Chờ tác vụ kết thúc')
    if self.m['file'] and not mb.askyesno('Đổi video','Thay phiên hiện tại? Hãy lưu trước nếu cần.'):return
    self.setproject(C.new(p))
 def setproject(self,m):
    self.region=None;self.bounds=[];self.stop();self.m=m;self.undo=[];self.redo=[];self.at=0;self.sel=None;self.ids.clear()
    p=m['file'];name=Path(p).name
    self.heading.config(text=name[:26])
    self.details.config(text=f"{m['w']} × {m['h']}  •  {m['fps']:.2f} fps")
    self.register(p)
    self.update();self.status('Đã nạp '+name)
    def thumbs():
        raw=L.run(['ffmpeg','-v','error','-i',p,'-vf',f"fps=10/{m['dur']/1000},scale=38:26:force_original_aspect_ratio=increase,crop=38:26",'-frames:v','10','-f','rawvideo','-pix_fmt','rgb24','-'])
        return [raw[i:i+2964] for i in range(0,len(raw)-2963,2964)]
    def show(frames):
        self.thumb[p]=[ppm(x,38,26) for x in frames];self.draw()
    self.job(thumbs,show)
    for c in m['clips']:
        if c['k'].startswith('A'):self.peaks(c['file'])
 def peaks(self,p):
    if p in self.wave:return
    self.wave[p]=[]
    def done(raw):self.wave[p]=[abs(i-128) for i in raw];self.draw()
    self.job(lambda:L.run(['ffmpeg','-v','error','-i',p,'-af','aformat=channel_layouts=mono,aresample=8000,aeval=abs(val(0)),aresample=400,volume=4','-ac','1','-ar','400','-f','u8','-']),done)
 def import_sub(self,p=None):
    p=p or fd.askopenfilename(filetypes=[('SRT','*.srt')])
    if not p:return
    if not self.m['file']:return self.status('Mở video trước')
    raw=Path(p).read_text(encoding='utf-8-sig')
    if p.lower().endswith('json'):data=json.loads(raw)
    else:
        data=E.parse(raw)
        if mb.askyesno('Track đích','Nhập vào S2 – Bản dịch?\nChọn No để nạp S1 – Chữ gốc.'):
            for r in data['rows']:r['subtitle']=r.pop('source')
    rows=[x for x in C.rows(data) if 0<=x['a']<x['b'] and x['a']<self.m['dur']]
    for x in rows:x['b']=min(x['b'],self.m['dur'])
    if len(rows)<len(C.rows(data)) and not mb.askyesno('Kiểm tra thời gian','Có câu ngoài video. Chỉ nhập các câu trong thời lượng?'):return
    for c in rows:
        if c['k'] in self.m['locked']:raise ValueError('Track đã khóa')
        if c['k']=='S2':
            peer=next((x for x in subtitles(self.m,'S1') if x['a']==c['a'] and x['b']==c['b']),None)
            if peer:c['pair']=peer['pair']
    self.mark();self.m['clips']+=rows;self.m['context']=data.get('context',self.m['context'])
    if rows:self.choose(rows[0],True)
 def save(self):
    if not self.m['file']:return
    p=fd.asksaveasfilename(defaultextension='.dmstudio')
    if p:Path(p).write_text(json.dumps(self.m,ensure_ascii=False),encoding='utf8')
 def load(self):
    if self.busy:return
    p=fd.askopenfilename(filetypes=[('DM Studio','*.dmstudio')])
    if p:
        m=json.loads(Path(p).read_text(encoding='utf8'))
        if not Path(m['file']).is_file():raise ValueError('Không thấy video gốc')
        self.setproject(m)
 def save_sub(self):
    k=simpledialog.askstring('Phụ đề','S1 / S2 / ASS (các lớp chữ đang bật)',initialvalue='S2')
    if not k or k.upper() not in ('S1','S2','ASS'):return
    k=k.upper();p=fd.asksaveasfilename(defaultextension='.ass' if k=='ASS' else '.srt')
    if not p:return
    if k=='ASS':Path(p).write_text(C.ass(self.m),encoding='utf8')
    else:E.write_srt([dict(start=c['a'],end=c['b'],text=c['text']) for c in subtitles(self.m,k)],'text',Path(p))
 def audio_out(self):
    if not self.m['audio']:return self.status('Không có âm thanh')
    p=fd.asksaveasfilename(defaultextension='.wav')
    if p:self.job(lambda:L.run(C.base()+['-i',self.m['file'],'-vn','-n',p]),lambda _:self.status('Đã tách âm'))
 def inspector(self,tab=None):
    c=self.current()
    tab=tab or ('Inspector' if c else 'AI Edit')
    self.tab=tab;clear(self.tabs);clear(self.prop);self.rc.yview_moveto(0)
    for name in ('AI Edit','Inspector','API'):
        btn(self.tabs,name,lambda n=name:self.inspector(n),name==tab)
    p=self.prop
    def caption(s):label(box(p),s,FG,12,True)
    if tab=='AI Edit':
        card=box(p,bg=FIELD,padx=8,pady=8);card.pack_configure(pady=10,padx=4)
        label(box(card,bg=FIELD),'DM  /  AI Editor',ACC,11,True)
        msg=label(box(card,bg=FIELD),self.reply,FG,10,wraplength=210,justify='left')
        card.bind('<Configure>',lambda e:msg.config(wraplength=max(165,e.width-34)))
        label(box(p),'Công cụ nhanh',DIM,9,True)
        for title in ['Dịch','Kiểm duyệt','Lồng tiếng']:
            btn(p,title,lambda t=title:self.dialog(t),False,'top',anchor='w')
        return
    if tab=='API':
        caption('Kết nối AI')
        provider=value(self.defaults.get('provider','Gemini'));model=value('');key=value('')
        combo(box(p),provider,['Gemini','OpenAI'],18)
        label(box(p),'ID model',DIM);entry(box(p),model,20)
        label(box(p),'API key',DIM);entry(box(p),key,20).config(show='•')
        def reload(*_):
            n=provider.get();key.set(self.keys.get(n,os.getenv(n.upper()+'_API_KEY','')));model.set(self.defaults.get(n,''))
        def apply():
            n=provider.get();self.keys[n]=key.get().strip();self.defaults.update({'provider':n,n:model.get().strip()});self.inspector('AI Edit')
        provider.trace_add('write',reload);reload()
        btn(p,'Dùng trong phiên',apply,True,'top')
        label(box(p),'Câu hỏi ngoài mẫu và lời tại đầu phát sẽ được gửi đến API đã chọn. Có thể tính phí.',DIM,wraplength=210,justify='left')
        return
    if not c:
        caption('Chọn clip trên timeline')
        return
    k=c['k'];caption(k+'   /   '+TRACKS[k])
    if k in self.m['locked']:return btn(p,'Mở khóa track',lambda:self.flag(k,'locked'),True,'top')
    defaults={'V1':dict(zoom=100,panx=50,pany=50,mirror=False,light=0,contrast=100,sat=100),'F1':dict(power=0,contrast=100,sat=100),'C1':dict(sigma=12,opacity=100),'V2':dict(opacity=100,w=30)}.get(k,{})
    if k.startswith('A'):defaults=dict(fadein=0,fadeout=0,vol=100,speed=1.)
    if k in TEXT:defaults=clip(k,0,100)['style']
    dest=c['style'] if k in TEXT else c
    for key,val in defaults.items():dest.setdefault(key,val)
    def apply_values(changes):
        if self.current() is not c or k in self.m['locked']:return
        self.mark();dest.update(changes);self.update()
    btn(p,'Đặt lại',lambda:apply_values(defaults),False,'top')
    def field(s,key,lo=None,hi=None,opts=None,style=False):
        obj=c['style'] if style else c
        row=box(p);label(row,s,DIM,width=10);v=value(obj[key])
        slider=None
        def change(*_):
            try:
                x=v.get()
                if lo is not None:
                    x=float(x) if key=='speed' else int(x)
                    if not lo<=x<=hi:return
                if key=='font' and not x:return
                self.edit(c,key,x,style)
                if slider is not None:slider.set(x)
            except ValueError:pass
        if opts:combo(row,v,opts,13)
        elif lo is not None:
            w=tk.Spinbox(row,from_=lo,to=hi,increment=.05 if key=='speed' else 1,textvariable=v,width=7,fg=FG,bg=FIELD,buttonbackground=FIELD,insertbackground=FG,bd=0)
            w.pack(side='right',padx=4,pady=3,ipady=3)
            if key not in ('a','b','offset'):
                slider=tk.DoubleVar(value=obj[key])
                ttk.Scale(row,from_=lo,to=hi,variable=slider,command=lambda x:v.set(round(float(x),2) if key=='speed' else round(float(x))),length=72,value=obj[key]).pack(side='right',fill='x',expand=True)
        else:entry(row,v)
        v.trace_add('write',change)
        if slider is not None:w._slider=slider
        if key=='dub':self.dubfield=(c,v)
    if k=='V1':
        caption('Khung hình')
        field('Phóng %','zoom',100,250)
        field('Tâm X %','panx',0,100);field('Tâm Y %','pany',0,100)
        row=box(p);btn(row,'Lật ngang',lambda:apply_values({'mirror':not c['mirror']}),c['mirror'])
        btn(row,'Về giữa',lambda:apply_values(dict(panx=50,pany=50)))
        caption('Màu sắc')
        field('Độ sáng','light',-80,80);field('Tương phản','contrast',0,200);field('Bão hòa','sat',0,250)
        row=box(p)
        for title,vals in [('Tự nhiên',(0,100,100)),('Rực rỡ',(3,110,135)),('Đen trắng',(0,110,0))]:
            btn(row,title,lambda v=vals:apply_values(dict(zip(('light','contrast','sat'),v)))).config(padx=3,font=('Segoe UI',-11))
    if k in TEXT:
        self.words=w=tk.Text(p,height=3,bg=FIELD,fg=FG,insertbackground=FG,bd=0,width=22,padx=6,pady=5,wrap='word')
        w.pack(fill='x',padx=4,pady=5);w.insert('1.0',c['text'])
        def rewrite(e):
            self.edit(c,'text',w.get('1.0','end-1c'));self.form()
        def typed(e):
            if w.edit_modified():
                w.edit_modified(False);rewrite(e)
        w.edit_modified(False);w.bind('<<Modified>>',typed)
        field('Phông','font',opts=self.fonts,style=True)
        field('Cỡ chữ','size',8,240,style=True)
        row=box(p)
        for key,s in [('bold','B'),('italic','I'),('underline','U')]:
            btn(row,s,lambda key=key:(self.edit(c,key,not c['style'][key],True),self.inspector()),c['style'][key])
        def pick(key):
            color=colorchooser.askcolor(c['style'][key])[1]
            if color:self.edit(c,key,color,True);self.inspector()
        for key,s in [('color','Chữ'),('edge','Viền')]:
            btn(row,s,lambda key=key:pick(key)).config(bg=c['style'][key],fg='black' if int(c['style'][key][1:3],16)>170 else 'white')
        row=box(p)
        for title,anchor,x in [('Trái',4,6),('Giữa',5,50),('Phải',6,94)]:
            btn(row,title,lambda a=anchor,x=x:apply_values(dict(anchor=a,x=x)),dest['anchor']==anchor)
        for title,y in [('Trên',15),('Dưới',86)]:btn(row,title,lambda y=y:apply_values(dict(y=y))).config(padx=3)
        field('Giãn chữ','spacing',0,20,style=True)
        field('Độ đục %','alpha',0,100,style=True)
        for s,key,hi in [('Viền','outline',20),('Bóng','shadow',20),('X %','x',100),('Y %','y',100)]:field(s,key,0,hi,style=True)
        field('Hiệu ứng','effect',opts=L.EFFECTS,style=True)
        btn(p,'Sao chép kiểu cho cả track',lambda:self.allstyle(c),False,'top')
        field('Vai','role')
        if k=='S2':field('Lời đọc','dub')
    if k.startswith('A'):
        field('Âm lượng','vol',0,200);field('Tốc độ','speed',.5,2)
        caption('Chuyển âm • ms')
        field('Tăng dần','fadein',0,5000);field('Giảm dần','fadeout',0,5000)
        field('Cắt đầu ms','offset',0,9999999)
    if k=='F1':
        c.setdefault('contrast',100);c.setdefault('sat',100)
        field('Độ sáng','power',-100,100);field('Tương phản','contrast',0,200);field('Bão hòa','sat',0,300)
    if k in ('V2','C1'):
        for key in 'xyw'+('h' if k=='C1' else ''):field(key.upper()+' %',key,1 if key in 'wh' else 0,100 if key in 'wh' else 99)
        if k=='C1' and c.get('blur'):field('Độ mờ','sigma',1,50)
        else:field('Độ đục','opacity',0,100)
        if k=='C1':btn(p,'Làm mờ / Che màu',lambda:(self.edit(c,'blur',not c.get('blur')),self.inspector()),bool(c.get('blur')),'top')
    caption('Thời gian • ms')
    field('Vào','a',0,c['b']-1);field('Ra','b',c['a']+1,max(c['b'],self.m['dur']))
    btn(p,'Đến đầu clip',lambda:self.seek(c['a']),False,'top')
 def allstyle(self,c):
    self.mark()
    for x in subtitles(self.m,c['k']):x['style']=deepcopy(c['style'])
    self.refresh()
 def flag(self,k,key):
    self.mark();a=self.m[key];a.remove(k) if k in a else a.append(k);self.update()
 def expand_tracks(self):
    self.compact=not self.compact
    self.more.config(text='Chi tiết' if self.compact else 'Thu gọn',fg=FG if self.compact else ACC)
    if self.compact:self.vertical.pack_forget()
    if self.compact:self.linkbtn.pack_forget()
    else:self.linkbtn.pack(side='left',before=self.selection)
    if not self.compact:self.vertical.pack(side='right',fill='y',before=self.tl)
    self.tl.yview_moveto(0);self.draw()
 def scale(self,v):
    self.zoom=max(1,min(30,self.zoom*v));self.zoomvar.set(round(100*math.log(self.zoom,30)));self.draw()
    self.center_head()
 def zoom_slide(self,n):
    self.zoom=30**(float(n)/100);self.draw();self.center_head()
 def center_head(self):
    w=self.tl.winfo_width()
    self.tl.xview_moveto(max(0,(120+self.at*self.factor-w/2)/(130+self.factor*self.m['dur'])))
 def draw(self):
    t=self.tl;t.delete('all');w=max(200,t.winfo_width());end=self.m['dur']
    self.factor=(w-130)*self.zoom/end;X=lambda a:120+a*self.factor
    self.lanes=[];self.hits=[]
    current=self.current() or {}
    lanes=timeline.layout(self.m,self.compact,current.get('k'))
    t.create_text(10,11,text='TRACKS   /   '+str(len(lanes)),fill=DIM,anchor='w',font=('Segoe UI',-10,'bold'))
    step=next((v for v in [100,200,500,1000,2000,5000,10000,15000,30000,60000,300000,600000] if v*self.factor>=64),max(1,end//10))
    for a in range(0,end,step):
        if X(a)>X(end)-30:break
        txt=clock(a)+(f'.{a%1000//100}' if step<1000 else '')
        t.create_text(X(a)+3,9,text=txt,fill=DIM,anchor='w',font=('Arial',-10))
        for n in range(5):
            x=X(a+step*n/5)
            if x<X(end):t.create_line(x,16 if not n else 19,x,22,fill=EDGE)
    y=23
    for k in lanes:
        items=subtitles(self.m,k)
        space=max(100,t.winfo_height()-24)
        h=(int(space*.43) if k=='V1' else int(space*.31) if k.startswith('A') else int(space*.26)) if self.compact else (43 if k=='V1' else 32)
        self.lanes.append((y,y+h,k))
        t.create_rectangle(0,y,X(end)+10,y+h-2,fill=PANEL if k!='V1' else FIELD,outline='')
        t.create_rectangle(2,y,118,y+h-2,fill=TINT,outline='')
        t.create_line(3,y+3,3,y+h-5,fill=RED,width=2)
        title=TRACKS[k]
        if self.compact:
            title={'S2':'Phụ đề','S1':'Chữ gốc','A1':'Giọng','A2':'Âm gốc','A3':'Nhạc'}.get(k,title)
        t.create_text(10,y+h/2,text=k+'  '+title,anchor='w',fill=DIM if k in self.m['hidden'] else ACC,font=('Segoe UI',-11))
        if not self.compact or k in self.m['locked']:
            t.create_text(89,y+h/2,text='L' if k in self.m['locked'] else '·',fill=DIM)
        t.create_text(108,y+h/2,text='○' if k in self.m['hidden'] else '●',fill=DIM if k in self.m['hidden'] else ACC,font=('Arial',-10))
        for c in items:
            a,b=X(c['a']),max(X(c['a'])+3,X(c['b']))
            self.hits.append((a,b,y,y+h,c))
            pics=self.thumb.get(self.m['file'])
            if k in TEXT:
                alt=c.get('role','A') not in ('A','1','NV1')
                color,edge=('#a52559','#db5385') if alt else ('#126c48','#38ad77')
                timeline.chip(t,a,b-1,y,h,color,edge)
                if b-a>45:
                    t.create_text(a+5,y+h/2,text=c['text'].replace('\n',' ')[:int((b-a-9)/10)],anchor='w',fill='#FFFFFF',font=('Segoe UI',-10))
            elif k=='V1':
                t.create_rectangle(a,y+1,b-1,y+h-3,fill='#214960',outline='#56819a')
                if pics:
                    for x in range(int(a)+1,int(b)-37,38):
                        idx=int((c['offset']+(x-a)/self.factor)*len(pics)/end)
                        t.create_image(x,y+2,anchor='nw',image=pics[min(len(pics)-1,idx)])
                timeline.wave(t,self.wave.get(self.m['file']),a,b,y+28+max(2,(h-31)//2),max(2,(h-33)//2),self.factor,c['offset'],color='#99d9f7')
                if b-a>90:
                    name=c['text'][:min(28,int((b-a-12)/8))]
                    t.create_rectangle(a+1,y+2,a+10+len(name)*7,y+16,fill='#151922',outline='')
                    t.create_text(a+5,y+9,text=name,anchor='w',fill='#FFFFFF',font=('Arial',-10,'bold'))
            elif k.startswith('A'):
                t.create_rectangle(a,y+1,b-1,y+h-3,fill='#354d38',outline='#70915d')
                timeline.wave(t,self.wave.get(c['file']),a,b,y+h*.58,max(4,h*.34),self.factor,c['offset'],c['speed'])
                if b-a>65:t.create_text(a+4,y+7,text=f"{c['vol']}%",anchor='w',fill='#deedd2',font=('Arial',-9))
            else:
                t.create_rectangle(a,y+1,b-1,y+h-2,fill=colors[k],outline='')
                if b-a>30:t.create_text(a+4,y+h/2,text=c['text'][:int((b-a-6)/9)],anchor='w',fill='#FFFFFF',font=('Segoe UI',-10))
            if c['id'] in self.ids or c.get('obsolete'):t.create_rectangle(a,y+2,b-1,y+h-3,outline=RED if c.get('obsolete') else FG,width=1.5)
        y+=h
    t.configure(scrollregion=(0,0,X(end)+10,y))
    self.selection.config(text=f'{len(self.ids)} đã chọn' if self.ids else '')
    self.head()
 def head(self):
    t=self.tl;x=120+self.factor*self.at;t.delete('head')
    t.create_line(x,7,x,550,fill=ACC,width=1,tags='head')
    t.create_polygon(x-5,1,x+5,1,x+5,7,x,12,x-5,7,fill=RED,tags='head')
 def down(self,e):
    t=self.tl;t.focus_set();x,y=t.canvasx(e.x),t.canvasy(e.y);self.drag=None
    for a,b,k in self.lanes:
        if a<=y<b and x<120:
            if x>=99:self.flag(k,'hidden')
            elif x>=80 and (not self.compact or k in self.m['locked']):self.flag(k,'locked')
            return
    for a,b,z,q,c in reversed(self.hits):
        if a<=x<b and z<=y<q:
            self.choose(c,True,bool(e.state&4))
            if c['k'] in self.m['locked']:return
            mode='a' if x-a<4 else 'b' if b-x<4 else 'move'
            group=[(v,v['a'],v['b'],v['offset']) for v in self.m['clips'] if v==c or (self.link and mode=='move' and c['pair'] and v['pair']==c['pair'])]
            if not any(v['k'] in self.m['locked'] for v,*_ in group):self.drag=(x,mode,group,False)
            return
    self.seek((x-120)/self.factor);self.drag='seek'
 def move(self,e):
    if not self.drag:return
    x=self.tl.canvasx(e.x)
    if self.drag=='seek':self.seek((x-120)/self.factor);return
    old,mode,group,moved=self.drag
    if not moved:
        if abs(x-old)<2:return
        self.mark();self.drag=(old,mode,group,True)
    d=round((x-old)/self.factor)
    if self.snap and not e.state&8:
        ends=[0,self.m['dur']]+[c[key] for c in self.m['clips'] if all(c!=v[0] for v in group) for key in ['a','b']]
        delta=min((a-b-d for a in ends for v,s,f,o in group for b in ([s,f] if mode=='move' else [s if mode=='a' else f])),key=abs)
        if abs(delta*self.factor)<=6:d+=delta
    if mode=='move':d=max(-min(v[1] for v in group),min(d,self.m['dur']-max(v[2] for v in group)))
    for c,a,b,o in group:
        if mode=='move':c.update(a=a+d,b=b+d)
        if mode=='a':
            c['a']=max(0,min(b-1,a+d))
            if c['k'].startswith('A') or c['k']=='V1':c['offset']=max(0,o+round((c['a']-a)*c['speed']))
        if mode=='b':c['b']=min(self.m['dur'],max(a+1,b+d))
    self.draw()
 def release(self,e):
    if self.drag and self.drag!='seek' and self.drag[-1]:self.choose(self.current(),True)
    self.drag=None
 def editable(self):return [c for c in self.m['clips'] if c['id'] in self.ids and c['k'] not in self.m['locked']]
 def delete(self):
    self.mark()
    for c in self.editable():self.m['clips'].remove(c)
    self.choose(None)
 def duplicate(self):
    self.mark()
    for c in self.editable():
        if c['b']>=self.m['dur']:continue
        d=deepcopy(c);d.update(id=C.uid(),pair=C.uid(),a=c['b'],b=min(self.m['dur'],2*c['b']-c['a']));self.m['clips'].append(d)
    self.update()
 def split(self):
    self.mark();pairs={}
    for c in self.editable():
        if c['a']<self.at<c['b']:
            d=deepcopy(c);d.update(id=C.uid(),pair=pairs.setdefault(c['pair'],C.uid()) if c['pair'] else C.uid(),a=self.at,offset=c['offset']+round((self.at-c['a'])*c['speed']))
            c['b']=self.at;self.m['clips'].append(d)
    self.update()
 def seek(self,ms):
    self.at=max(0,min(self.m['dur']-1,round(ms)));self.form();self.head();self.refresh()
 def canvas_down(self,e):
    self.view.focus_set();self.boxdrag=None
    if self.region is not None:
        self.region=(e.x,e.y);return
    for x,y,r,b,c in reversed(getattr(self,'bounds',[])):
        if x-5<=e.x<=r+5 and y-5<=e.y<=b+5:
            self.choose(c)
            if c['k'] not in self.m['locked']:
                s=c['style'] if c['k'] in TEXT else c
                self.boxdrag=(c,e.x,e.y,s.copy(),abs(e.x-r)<9)
            return
 def canvas_move(self,e):
    if self.region:
        self.view.delete('region');self.view.create_rectangle(*self.region,e.x,e.y,outline=RED,width=2,tags='region');return
    if not getattr(self,'boxdrag',None):return
    c,x,y,s,resize=self.boxdrag;self.mark((c['id'],'drag'))
    t=c['style'] if c['k'] in TEXT else c
    if resize:
        key='size' if c['k'] in TEXT else 'w'
        t[key]=max(8,min(240 if key=='size' else 100,s[key]+e.x-x))
    else:
        for k,delta,z in [('x',e.x-x,self.W),('y',e.y-y,self.H)]:t[k]=max(0,min(99,round(s[k]+100*delta/z)))
    self.inspector();self.refresh()
 def stop(self):
    self.epoch+=1;self.playing=False;self.playbtn.config(image=icons.icon(self.playbtn,'play'))
    for p in self.procs:
        if p.poll() is None:p.terminate()
    self.procs=[]
    if getattr(self,'timer',None):self.r.after_cancel(self.timer);self.timer=None
 def toggle(self):
    if self.playing:self.stop();self.form()
    else:self.refresh(True)
 def refresh(self,play=False):
    self.stop()
    if not self.m['file']:
        self.view.delete('all')
        x=self.view.winfo_width()/2;y=self.view.winfo_height()/2
        w=max(1,min(x-22,(y-20)*16/9));h=w*9/16
        self.view.create_rectangle(x-w,y-h,x+w,y+h,fill='#10182b',outline=EDGE)
        self.view.create_text(x,y,text='Chưa có video tại vị trí đầu phát',fill='#94A1B7',font=('Segoe UI',-13))
        return
    self.playing=play;self.playbtn.config(image=icons.icon(self.playbtn,'pause' if play else 'play'))
    self.timer=self.r.after(65,self.decode)
 def decode(self):
    self.timer=None
    if 'V1' in self.m['hidden']:self.view.delete('all');self.stop();return
    ep=self.epoch;play=self.playing;m=deepcopy(self.m);start=self.at
    size=(max(10,self.view.winfo_width()-4),max(10,self.view.winfo_height()-4))
    def spawn(args,**kw):
        p=proc(args,**kw);self.procs.append(p)
        if ep!=self.epoch:p.terminate()
        return p
    def work():
        try:
            with tempfile.TemporaryDirectory() as d:
                sound=C.mix(m,d,start) if play and shutil.which('ffplay') else None
                if ep!=self.epoch:return
                args,g,w,h=C.video(m,d,start,size,24 if play else None)
                with tempfile.TemporaryFile() as err:
                    args+=['-filter_complex',g,'-map','[v]']+([] if play else ['-frames:v','1'])+['-pix_fmt','rgb24','-f','rawvideo','-']
                    with spawn(args,cwd=d,stdout=subprocess.PIPE,stderr=err) as p:
                        n=0;audio=None
                        while ep==self.epoch:
                            data=p.stdout.read(w*h*3)
                            if len(data)!=w*h*3:break
                            if not n:
                                begin=time.monotonic()
                                if sound:audio=spawn(['ffplay','-v','error','-nodisp','-autoexit',str(sound)],stderr=subprocess.DEVNULL)
                            delay=begin+n/24-time.monotonic()
                            if delay>0:time.sleep(delay)
                            if delay>-.12 or n==0:self.q.put(lambda data=data,t=start+round(n*1000/24):self.paint(data,w,h,t) if ep==self.epoch else None)
                            n+=1
                        if ep!=self.epoch and p.poll() is None:p.terminate()
                        p.wait()
                        if audio:
                            if audio.poll() is None:audio.terminate()
                            audio.wait()
                        if ep==self.epoch and not n:
                            err.seek(0);raise ValueError(err.read().decode(errors='replace')[-250:] or 'Không có frame tại mốc này')
                if play:self.q.put(lambda:self.end(ep))
        except Exception as exc:self.q.put(lambda s=str(exc):self.end(ep,s))
    task(work)
 def end(self,ep,s=''):
    if ep==self.epoch:
        self.stop();self.form()
        if s:self.status(s)
        else:self.at=0;self.form();self.head();self.refresh()
 def paint(self,data,w,h,t):
    self.at=t;self.W=w;self.H=h;self.pic=ppm(data,w,h)
    v=self.view;v.delete('all');x=(v.winfo_width()-w)/2;y=(v.winfo_height()-h)/2
    v.create_image(x,y,anchor='nw',image=self.pic);self.bounds=[]
    for c in self.m['clips']:
        k=c['k']
        if k in self.m['hidden'] or not c['a']<=t<c['b']:continue
        if k in TEXT:
            s=c['style'];cx=x+s['x']*w/100;cy=y+s['y']*h/100
            H=max(14,s['size']*min(w,h)/720*1.3);W=min(w,max(50,len(c['text'])*H*.49))
            cx+=({4:1,6:-1}.get(s.get('anchor'),0))*W/2
            rect=(cx-W/2,cy-H/2,cx+W/2,cy+H/2)
        elif k in ('C1','V2'):
            a=x+c['x']*w/100;b=y+c['y']*h/100;rect=(a,b,a+c['w']*w/100,b+c['h']*h/100)
        else:continue
        self.bounds.append((*rect,c))
        if self.sel==c['id'] and not self.playing:
            v.create_rectangle(*rect,outline=BLUE)
            for a in rect[::2]:
                for b in rect[1::2]:v.create_rectangle(a-3,b-3,a+3,b+3,fill=FG,outline=BLUE)
    if self.grid_on:
        for f in (1/3,2/3):
            v.create_line(x+w*f,y,x+w*f,y+h,fill='#ebebeb',dash=(3,4))
            v.create_line(x,y+h*f,x+w,y+h*f,fill='#ebebeb',dash=(3,4))
    self.head();self.time.config(text=clock(t)+' / '+clock(self.m['dur']))
    if self.playing:
        self.sync=True
        for k,var in self.fields.items():
            c=next((c for c in self.m['clips'] if c['k']==k and c['a']<=t<c['b']),None);var.set(c['text'] if c else '')
        self.sync=False
 def photo(self):
    if not self.m['file']:return
    p=fd.asksaveasfilename(defaultextension='.png')
    if not p:return
    with tempfile.TemporaryDirectory() as d:
        args,g,*_=C.video(self.m,d,self.at)
        L.run(args+['-filter_complex',g,'-map','[v]','-frames:v','1','-n',p],d)
 def export(self):
    if not self.m['file']:return self.status('Chọn video trước')
    p,f=pop(self.r,'Xuất MP4');name=value(Path(self.m['file']).stem+'_DM');res=value('Gốc');fps=value('Gốc');quality=value('19')
    for s,v,opts in [('Tên video',name,None),('Cạnh ngắn',res,['Gốc','720','1080','1440','2160']),('FPS',fps,['Gốc',24,25,30,50,60]),('H.264 • CRF',quality,[16,19,22,26])]:
        row=box(f);label(row,s,width=14);combo(row,v,opts,24) if opts else entry(row,v,24)
    label(box(f),'Dùng các lớp đang bật • H.264 / AAC',DIM)
    def start():
        dest=fd.asksaveasfilename(initialfile=Path(name.get()).stem+'.mp4',defaultextension='.mp4',parent=p)
        if not dest:return
        m=deepcopy(self.m);a=0 if res.get()=='Gốc' else int(res.get());b=None if fps.get()=='Gốc' else int(fps.get());cr=int(quality.get())
        self.stop();p.destroy();self.status('Đang xuất MP4…')
        self.job(lambda:C.export(m,dest,a,b,cr),lambda x:self.status('Đã xuất '+dest),lambda s:mb.showerror('Xuất video',s))
    btn(f,'Đóng',p.destroy);btn(f,'Xuất video',start,True,'right')
 def problems(self):
    msgs=[];m=self.m;aud=subtitles(m,'A1')
    for k in ('S1','S2','A1'):
        prev=None
        for c in subtitles(m,k):
            def issue(s):msgs.append((c,k+'  '+E.stamp(c['a'])+'   '+s))
            if c['b']>m['dur'] or c['b']<=c['a']:issue('Sai thời gian')
            if prev and prev['b']>c['a']:issue('Trùng thời gian')
            if k=='S1' and not any(x['pair']==c['pair'] for x in subtitles(m,'S2')):issue('Thiếu bản dịch')
            if k=='S2':
                if C.bad(c['text']) or C.dialogue.invalid(c['text'],''):issue('Kiểm tra nội dung')
                a=next((a for a in aud if a['pair']==c['pair']),None)
                if not a:issue('Chưa có giọng')
                elif abs(a['a']-c['a'])>80 or abs(a['b']-c['b'])>120:issue('Kiểm tra nhịp đọc')
            if c.get('obsolete'):issue('Lời đọc đã thay đổi')
            prev=c
    return msgs
 def errors(self):
    p,f=pop(self.r,'Kiểm tra • Chọn câu để sửa')
    issues=self.problems()
    lst=tk.Listbox(f,width=52,height=12,bg=BAR,fg=FG,selectbackground=RED,bd=0);lst.pack(fill='both',expand=True)
    for c,s in issues:lst.insert('end',s)
    if not issues:lst.insert('end','Không phát hiện lỗi theo quy tắc tại máy')
    def jump(action=None):
        if not issues or not lst.curselection():return
        c=issues[lst.curselection()[0]][0];p.destroy();self.choose(c,True)
        if action:self.dialog(action)
    btn(f,'Đến câu',jump);btn(f,'Dịch lại',lambda:jump('Dịch'));btn(f,'Tạo giọng',lambda:jump('Lồng tiếng'));btn(f,'Đóng',p.destroy)
 def dialog(self,op,ocr=False):
    if not self.m['file']:return self.status('Mở video trước')
    if op=='Sửa lỗi':return self.errors()
    if self.busy:return self.status('Một tác vụ đang chạy')
    asr=op=='Tách phụ đề';tts=op=='Lồng tiếng';review=op=='Kiểm duyệt'
    p,f=pop(self.r,op+' thủ công')
    out='S1' if asr else 'A1' if tts else 'S2'
    src='S2' if tts else 'S1'
    def param(s,initial,choices=None,free=False):
        row=box(f);label(row,s,DIM,width=16);v=value(initial)
        if choices:combo(row,v,choices,33,free)
        else:entry(row,v,35)
        return v
    if not asr:
        scope=param('Phạm vi','Đang chọn' if self.ids else 'Toàn bộ',['Toàn bộ','Đang chọn','Chỉ còn thiếu'])
        label(box(f),src+'   →   '+out+'     •     Ctrl + nhấn để chọn nhiều câu',BLUE)
    if tts:
        engine=param('Kênh TTS','piper',list(C.channels.VOICES))
        voice=param('Giọng',C.channels.VOICES['piper'][0],sum(C.channels.VOICES.values(),[]))
        engine.trace_add('write',lambda *_:voice.set(C.channels.VOICES[engine.get()][0]))
        label(box(f),'Cài kênh đã chọn bằng Cai_TTS.cmd trước khi chạy.',DIM)
    elif asr:
        engine=param('Phương pháp','OCR · Tesseract' if ocr else 'Phụ đề nhúng',['Phụ đề nhúng','Whisper · Trung','OCR · Tesseract'])
        model=param('Model / mã OCR','chi_sim')
        btn(f,'Chọn thư mục faster-whisper',lambda:model.set(fd.askdirectory(parent=p)),False,'top')
    else:
        provider=param('Nhà cung cấp',self.defaults.get('provider','Gemini'),['Gemini','OpenAI'])
        model=param('ID model',self.defaults.get(provider.get(),''),['gemini-2.5-flash','gemini-2.5-pro','gpt-4.1','gpt-4o-mini'],True)
        key=param('API key','');f.winfo_children()[-1].winfo_children()[-1].configure(show='•')
        def switch(*_):
            n=provider.get();key.set(self.keys.get(n,os.getenv(n.upper()+'_API_KEY','')));model.set(self.defaults.get(n,''))
        provider.trace_add('write',switch);switch()
        prompt=param('Prompt bổ sung',self.m['context'])
        label(box(f),'Gửi lời thoại và ngữ cảnh đến API đã chọn • có thể tính phí',DIM)
    note=label(box(f),'Chưa bắt đầu',GREEN,wraplength=430,justify='left')
    bar=ttk.Progressbar(f);bar.pack(fill='x',pady=8)
    foot=box(f);running=[False];cancel=threading.Event()
    def close():
        if running[0]:cancel.set();note.config(text='Chờ tác vụ hiện tại kết thúc, bỏ kết quả…')
        else:p.destroy()
    p.protocol('WM_DELETE_WINDOW',close)
    btn(foot,'Đóng / Hủy',close)
    def finish(s):
        self.busy=running[0]=False;bar.stop();bar.configure(mode='determinate',value=100 if s.startswith('Hoàn tất') else 0);go.config(state='normal');note.config(text=s);self.status(s)
    def start():
        if self.busy:return
        if out in self.m['locked']:return note.config(text='Mở khóa '+out+' trước')
        m=deepcopy(self.m);model_id='' if tts else model.get().strip()
        dest={c['pair']:c for c in subtitles(m,out)}
        targets=[]
        if not asr:
            pairs={c['pair'] for c in m['clips'] if c['id'] in self.ids and c['pair']}
            targets=[c for c in subtitles(m,src) if scope.get()!='Đang chọn' or c['id'] in self.ids or c['pair'] in pairs]
            if scope.get()=='Chỉ còn thiếu':targets=[c for c in targets if c['pair'] not in dest or dest[c['pair']].get('obsolete') or C.bad(dest[c['pair']]['text'])]
            if not targets:return note.config(text='Không có câu phù hợp. Kiểm tra track và phạm vi.')
        if tts:
            name=engine.get();v=voice.get()
            if v not in C.channels.VOICES[name]:return note.config(text='Chọn giọng đúng kênh')
        elif asr:name=engine.get()
        else:
            name=provider.get();token=key.get().strip();context=prompt.get()
            if not model_id or not token:return note.config(text='Nhập ID model và API key')
            self.defaults.update({'provider':name,name:model_id});self.keys[name]=token
        self.busy=running[0]=True;cancel.clear();go.config(state='disabled');bar.configure(mode='indeterminate');bar.start()
        begin=time.monotonic();note.config(text='Đang xử lý…')
        def log(s):self.q.put(lambda:note.config(text=s) if running[0] else None)
        def job():
            if asr:
                if name=='Phụ đề nhúng':
                    data=E.parse(L.run(C.base()+['-i',m['file'],'-map','0:s:0','-f','srt','-']).decode('utf8'))
                elif name.startswith('Whisper'):
                    import scan
                    data=dict(rows=scan.listen(m['file'],model_id))
                else:data=dict(rows=C.ocr(m,model_id,cancel,log))
                return C.rows(data),''
            if tts:return C.tts(targets,name,v,Path.home()/'DMStudioAudio'/C.uid(),log),''
            result=[];scene=subtitles(m,'S1');error=''
            for pos in range(0,len(targets),16):
                if cancel.is_set():break
                batch=targets[pos:pos+16];ids=[c['id'] for c in batch]
                selected={i for i,c in enumerate(scene) if c['id'] in ids}
                payload=dict(context=context,targets=ids,scene=[dict(id=c['id'],source=c['text'],speaker=c['role'],ms=c['b']-c['a'],previous=dest.get(c['pair'],{}).get('text','')) for i,c in enumerate(scene) if any(abs(i-n)<=4 for n in selected)])
                log(f'Đang xử lý {pos+1}–{pos+len(batch)} / {len(targets)}')
                try:
                    reply=C.ask(name,model_id,token,E.SYSTEM+C.dialogue.RULES+' Giữ nguyên ID chuỗi.'+(' Biên tập lại previous, sửa thiếu ý, xưng hô, phủ định, số liệu.' if review else ''),payload)
                    valid=C.collect(reply,ids)
                except Exception as exc:error=str(exc);break
                for c in batch:
                    if c['id'] not in valid:continue
                    text,dub=valid[c['id']]
                    old=dest.get(c['pair'])
                    item=deepcopy(old) if old else clip('S2',c['a'],c['b'],role=c['role'],pair=c['pair'])
                    item.update(text=text,dub=dub,manual=False);result.append(item)
            return result,error
        def done(data):
            result,error=data
            if cancel.is_set():return finish('Đã hủy • không ghi kết quả')
            if self.m['file']!=m['file'] or out in self.m['locked']:return finish('Phiên đã đổi hoặc track bị khóa')
            self.mark();n=0
            for c in result:
                old=dest.get(c['pair']);now=next((a for a in subtitles(self.m,out) if a['pair']==c['pair']),None)
                origin=next((x for x in targets if x['pair']==c['pair']),None)
                if now!=old or (origin and self.current(origin['id'])!=origin):continue
                if review or (old and old.get('manual')):
                    if not mb.askyesno('Duyệt thay đổi',f"Hiện tại\n{(old or {}).get('text','')}\n\nĐề xuất\n{c['text']}\n\nChấp nhận?",parent=p):continue
                if now:self.m['clips'].remove(now)
                if out=='S2' and old and (old['dub'] or old['text'])!=c['dub']:
                    for a in subtitles(self.m,'A1'):
                        if a['pair']==c['pair']:a['obsolete']=True
                self.m['clips'].append(c);n+=1
                if tts:self.peaks(c['file'])
            total=len(result) if asr else len(targets)
            self.update();finish(('Hoàn tất' if n and n==total else 'Cần kiểm tra')+f' • {out}   {n}/{total}   • {time.monotonic()-begin:.1f}s\n'+error)
        self.job(job,done,finish)
    go=btn(foot,'Bắt đầu '+op.lower(),start,True,'right')
def ppm(raw,w,h):
    return tk.PhotoImage(data=f'P6\n{w} {h}\n255\n'.encode()+raw,format='ppm')
