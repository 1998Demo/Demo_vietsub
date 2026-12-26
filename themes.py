"""DM Editor color schemes and preference storage."""
import json, re, os, tempfile
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser
# Name, accent, workspace, bar, surface, input, text, muted.
ROWS = [
 ('NHQTools','F32952','14161B','20232A','292E38','353B46','F5F6FA','B7BCCA'),
 ('Default Dark','00DBC1','101416','191F21','22282A','30383B','EDF6F6','A4B5B8'),
 ('Legacy Dark','44BEF5','121419','22262E','282D37','343946','F5F6FA','B6BFCE'),
 ('Catppuccin','CBA6F7','11111B','181825','1E1E2E','313244','CDD6F4','A6ADC8'),
 ('Dracula','BD93F9','191A21','21222C','282A36','404352','F8F8F2','BBC2DA'),
 ('Everforest','A7C080','232A2E','2D353B','343F44','414B50','D3C6AA','AAB8A9'),
 ('Gruvbox Material','EB9054','191817','222120','292827','373331','E6D5B8','BAAE99'),
 ('Monokai','A6E22E','171814','21221D','282923','393A32','F8F8F2','B7B7A7'),
 ('Nord','88C0D0','242933','2E3440','3B4252','464F62','ECEFF4','CAD3E2'),
 ('One Dark Pro','61AFEF','171A20','21252B','282C34','343B47','E6E9EF','ABB2BF'),
 ('Tokyo Night','7AA2F7','15161E','1A1B26','222436','2F3449','D0D8FF','A5AFD0'),
 ('Solarized Dark','2AA198','001F27','002B36','073642','104753','E0E9DB','AEC5C7'),
 ('Vesper','FFC799','101010','191919','242424','333333','F3EFEA','BCB7B0'),
 ('Default Light','0F8D83','DAE0E5','F2F5F7','FFFFFF','E8EDF1','17202A','495967'),
 ('Catppuccin Latte','8839EF','DCE0E8','E6E9EF','EFF1F5','CCD0DA','343648','565A71'),
 ('Solarized Light','2B857C','E4DBC4','EEE8D5','FDF6E3','EAE2CA','274654','4E6368')]
PRESETS={r[0]:dict(zip(('RED','BG','BAR','PANEL','FIELD','FG','DIM'),['#'+v for v in r[1:]])) for r in ROWS}
DEFAULT='Gruvbox Material'
def location():
    return Path.home()/'.dm_editor'/'theme.json'
def load():
    try:
        data=json.loads(location().read_text(encoding='utf8'))
        if not isinstance(data,dict) or data.get('name') not in PRESETS:raise ValueError()
        opts=data.get('colors',{})
        if not isinstance(opts,dict):raise ValueError()
        return data['name'],{k:v for k,v in opts.items() if k in PRESETS[DEFAULT] and isinstance(v,str) and re.fullmatch('#[0-9a-fA-F]{6}',v)}
    except (ValueError,TypeError,OSError):return DEFAULT,{}
def save(name,colors):
    p=location();p.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf8',dir=p.parent,delete=False) as f:
        json.dump(dict(name=name,colors=colors),f)
    os.replace(f.name,p)
def rgb(c):return [int(c[i:i+2],16) for i in (1,3,5)]
def mix(a,b,t):
    return '#'+''.join('%02X'%round(x*(1-t)+y*t) for x,y in zip(rgb(a),rgb(b)))
def ink(c):
    r,g,b=rgb(c)
    return '#171512' if r*.299+g*.587+b*.114>143 else '#FFFEFD'
def palette(name,custom):
    a={**PRESETS[name],**custom}
    light=ink(a['PANEL'])!='#FFFEFD'
    a.update(INK=ink(a['RED']),HOVER=mix(a['PANEL'],a['FG'],.14),
        TINT=mix(a['PANEL'],a['RED'],.21),EDGE=mix(a['PANEL'],a['FG'],.23),
        GREEN='#156942' if light else '#77D9A5',BLUE='#1464A6' if light else '#64C8FA')
    a['ACC']=mix(a['RED'],a['FG'],.27 if light else .17)
    return a

def popup(ui):
    if getattr(ui,'picker',None) and ui.picker.winfo_exists():
        ui.picker.destroy();return
    b=ui.themebutton;a=ui.palette
    bg=a['FIELD'];fg=a['FG'];accent=a['RED']
    p=ui.picker=tk.Toplevel(ui.r,bg=bg,highlightbackground=a['EDGE'],highlightthickness=1)
    p.overrideredirect(True);p.transient(ui.r)
    def close(e=None):
        if p.winfo_exists():p.destroy()
    def choose(name):
        close();ui.theme_change(name,{})
    def outside(e):
        if e.widget.winfo_toplevel()!=p and e.widget not in (b,ui.dot):close()
    ids=[(event,ui.r.bind(event,fn,add='+')) for event,fn in [('<ButtonPress>',outside),('<Escape>',close),('<Configure>',lambda e:close() if e.widget==ui.r else None)]]
    def cleanup(e):
        if e.widget==p:
            for event,token in ids:ui.r.unbind(event,token)
    p.bind('<Destroy>',cleanup);p.bind('<Escape>',close)
    body=tk.Frame(p,bg=bg,padx=10,pady=9);body.pack()
    for section,rows in [('THEME TỐI  (13)',ROWS[:13]),('THEME SÁNG  (3)',ROWS[13:])]:
        tk.Label(body,text=section,fg=a['DIM'],bg=bg,font=('Segoe UI',-10,'bold')).pack(anchor='w',pady=(3,4))
        grid=tk.Frame(body,bg=bg);grid.pack(fill='x')
        for i,row in enumerate(rows):
            n=row[0];active=n==ui.theme_name
            base=a['TINT'] if active else bg
            f=tk.Frame(grid,width=149,height=29,bg=base,highlightthickness=1,highlightbackground=accent if active else bg,cursor='hand2')
            f.grid(row=i//2,column=i%2,padx=1,pady=1);f.pack_propagate(False)
            sw=tk.Canvas(f,width=16,height=16,highlightthickness=0,bg=base);sw.pack(side='left',padx=(6,4))
            sw.create_rectangle(1,1,15,15,fill=PRESETS[n]['PANEL'],outline=a['EDGE'])
            sw.create_oval(4,4,12,12,fill=accent if active else PRESETS[n]['RED'],outline='')
            t=tk.Label(f,text=n,bg=base,fg=a['ACC'] if active else fg,font=('Segoe UI',-11,'bold' if active else 'normal'));t.pack(side='left')
            for w in (f,sw,t):
                w.bind('<Button-1>',lambda e,n=n:choose(n))
                w.bind('<Enter>',lambda e,f=f:f.config(highlightbackground=accent))
                w.bind('<Leave>',lambda e,f=f,active=active:f.config(highlightbackground=accent if active else bg))
    tk.Frame(body,bg=a['EDGE'],height=1).pack(fill='x',pady=8)
    def customize():close();custom_dialog(ui)
    tk.Button(body,text='Tùy chỉnh màu & phong cách…',command=customize,font=('Segoe UI',-11,'bold'),bg=accent,fg=a['INK'],bd=0,pady=5,cursor='hand2').pack(fill='x')
    p.update_idletasks()
    if not p.winfo_exists():return
    x=min(b.winfo_rootx()+b.winfo_width()-p.winfo_reqwidth(),p.winfo_screenwidth()-p.winfo_reqwidth()-6)
    y=min(b.winfo_rooty()+b.winfo_height()+6,p.winfo_screenheight()-p.winfo_reqheight()-6)
    p.geometry(f'+{max(0,x)}+{max(0,y)}');p.lift();p.focus_set()

def custom_dialog(ui):
    a=ui.palette
    p=tk.Toplevel(ui.r,bg=a['PANEL']);p.title('Tùy chỉnh • '+ui.theme_name);p.transient(ui.r);p.grab_set()
    p.geometry(f'+{ui.r.winfo_rootx()+ui.r.winfo_width()//2-150}+{ui.r.winfo_rooty()+90}')
    draft=ui.custom.copy();buttons={}
    def refresh():
        sample=palette(ui.theme_name,draft)
        for key,b in buttons.items():b.config(bg=sample[key],fg=ink(sample[key]),text=sample[key])
        preview.config(fg=sample['FG'],bg=sample['PANEL'],highlightbackground=sample['RED'])
    def pick(k):
        c=colorchooser.askcolor(buttons[k]['bg'],parent=p)[1]
        if c:draft[k]=c.upper();refresh()
    preview=tk.Label(p,text='DM Tool    /    Xem trước',font=('Segoe UI',-14,'bold'),highlightthickness=2,pady=10)
    preview.grid(row=0,column=0,columnspan=3,sticky='ew',padx=12,pady=12)
    for i,(key,title) in enumerate([('RED','Màu nhấn'),('BG','Nền chính'),('BAR','Thanh công cụ'),('PANEL','Bảng điều khiển'),('FIELD','Ô nhập liệu'),('FG','Chữ chính'),('DIM','Chữ phụ')],1):
        tk.Label(p,text=title,bg=a['PANEL'],fg=a['FG']).grid(row=i,column=0,columnspan=2,sticky='w',padx=12)
        buttons[key]=tk.Button(p,command=lambda k=key:pick(k),bd=0,width=11,pady=4)
        buttons[key].grid(row=i,column=2,padx=12,pady=3)
    def apply():p.destroy();ui.theme_change(ui.theme_name,draft)
    for i,(title,fn) in enumerate([('Đặt lại',lambda:(draft.clear(),refresh())),('Hủy',p.destroy),('Áp dụng',apply)]):
        tk.Button(p,text=title,command=fn,bd=0,bg=a['RED'] if i==2 else a['FIELD'],fg=a['INK'] if i==2 else a['FG'],padx=9,pady=6).grid(row=8,column=i,padx=9,pady=12)
    refresh()
