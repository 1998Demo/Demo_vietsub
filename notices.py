"""Local notification inbox. Only notification preferences are stored on disk."""
import json
import os
import shutil
import time
import tkinter as tk
from tkinter import ttk
from pathlib import Path
from importlib.util import find_spec
import channels
import qwen_local as qwen
import themes
import icons

def checks(model,cloud):
    import studio_core as _sc
    rows=[]
    for exe,help in [('ffmpeg','Dựng và xuất video'),('ffprobe','Đọc thông số video'),
                     ('ffplay','Nghe âm thanh khi xem trước')]:
        if not shutil.which(exe):
            rows.append((exe,help+' · Cài '+exe+' và thêm vào PATH. Khởi động lại TunVN.', 'folder'))
    if not _sc.find_tesseract_exe():
        rows.append(('tesseract','OCR phụ đề cứng · Cài Tesseract trong Trung tâm hệ thống.', 'folder'))
    if find_spec('faster_whisper') is None:
        rows.append(('Whisper','Bóc giọng nói · Cài faster-whisper trong môi trường Python của TunVN.','folder'))
    try:
        models={r['name'] for r in qwen.request('/api/tags')['models']}
        if model not in models:
            available=', '.join(sorted(models.intersection(qwen.MODELS.values())))
            rows.append(('Qwen3','Thiếu '+model+'. '+('Có thể chọn '+available+' trong Dịch.' if available else 'Chạy Cai_Qwen3.cmd để tải model.'),'translate' if available else 'folder'))
    except (RuntimeError,ValueError,KeyError,TypeError,OSError):
        rows.append(('Ollama','Chưa kết nối được Ollama tại 127.0.0.1:11434. Mở Ollama rồi kiểm tra lại.','folder'))
    for k in channels.VOICES:
        if not channels.interpreter(k).is_file():
            rows.append((k,'Lồng tiếng · Chạy Cai_TTS.cmd và chọn '+k+'.','folder'))
        elif k=='piper':
            missing=[v for v in channels.VOICES[k] if not any(all((d/(v+s)).is_file() for s in ('.onnx','.onnx.json')) for d in (channels.MODELS/'piper', channels.MODELS/'tts'/'piper', channels.MODELS))]
            if missing:rows.append((k,'Thiếu tệp giọng '+', '.join(missing)+'. Chạy Cai_TTS.cmd.','folder'))
    if not cloud:rows.append(('AI đám mây','Tùy chọn · Thiếu API key hoặc ID model cho trợ lý. Qwen3 offline vẫn dùng được nếu đã cài.','api'))
    return rows

class Inbox:
    def __init__(self):
        self.events=[]
        self.missing=[]
    def add(self,kind,title,body,action=None):
        now=time.time()
        for item in self.events:
            if now-item['time']<30 and (kind,title,body)==(item['kind'],item['title'],item['body']):
                item.update(count=item['count']+1,time=now,read=False)
                self.events.remove(item)
                self.events.insert(0,item)
                return False
        self.events.insert(0,dict(kind=kind,title=title,body=body,action=action,time=now,read=False,count=1))
        del self.events[100:]
        return True
    def unread(self):
        return sum(not i['read'] for i in self.events)
    def acknowledge(self):
        for i in self.events:i['read']=True

class Bell:
    def __init__(self,ui,parent):
        self.ui=ui
        self.inbox=Inbox()
        self.panel=None
        self.busy=False
        self.mode='Thông báo'
        self.summary='Chưa kiểm tra'
        self.path=themes.location().with_name('notifications.json')
        self.opts={'Âm báo lỗi':False,'Báo hoàn tất':True,'Kiểm tra khi mở':True}
        self.defaults={'local_model':next(iter(qwen.MODELS)),'tts_engine':'piper','tts_voice':channels.VOICES['piper'][0]}
        try:
            saved=json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(saved,dict):
                if saved.get('local_model') in qwen.MODELS:self.defaults['local_model']=saved['local_model']
                engine=saved.get('tts_engine')
                if isinstance(engine,str) and engine in channels.VOICES and saved.get('tts_voice') in channels.VOICES[engine]:
                    self.defaults.update(tts_engine=engine,tts_voice=saved['tts_voice'])
                self.opts.update({k:v for k,v in saved.items() if k in self.opts and type(v)==bool})
        except (OSError,ValueError):pass
        if hasattr(ui,'defaults') and isinstance(ui.defaults,dict):
            ui.defaults.update(self.defaults)
        self.icon=tk.Canvas(parent,width=38,height=32,highlightthickness=0,cursor='hand2',takefocus=1)
        self.icon.pack(side='right',padx=4,pady=6)
        for key in ('<Button-1>','<Return>'):
            self.icon.bind(key,self.toggle)
        ui.r.bind('<Control-Shift-N>',self.toggle,add='+')
        icons.hint(self.icon,'Thông báo và thiết lập · Ctrl + Shift + N')
        self.paint()
        if self.opts['Kiểm tra khi mở']:ui.r.after(1200,self.scan)

    def _colors(self):
        tm=getattr(self.ui,'tm',None)
        if tm is not None and hasattr(tm,'colors'):
            c=tm.colors
            return {
                'BAR':c.get('header_bg','#131A20'),
                'FG':c.get('text_primary','#F1F5F7'),
                'ACC':c.get('accent','#50E3BE'),
                'FIELD':c.get('input_bg','#1F2931'),
                'HOVER':c.get('hover_bg','#202B32'),
                'DIM':c.get('text_secondary','#A9B5C0'),
                'PANEL':c.get('main_panel_bg','#171E24'),
            }
        return self.ui.palette

    def paint(self):
        c=self.icon;p=self._colors()
        c.config(bg=p['BAR']);c.delete('all')
        c.create_line(10,21,12,18,12,12,15,8,19,8,23,12,23,18,25,21,10,21,fill=p['FG'],width=2,joinstyle='round')
        c.create_line(16,24,19,24,fill=p['FG'],width=2,capstyle='round')
        n=self.inbox.unread()
        if n:
            c.create_oval(22,0,41,18,fill='#C83250',outline='')
            c.create_text(31,9,text=str(n) if n<=99 else '99+',fill='white',font=('Segoe UI',-10,'bold'))
        elif self.inbox.missing:c.create_oval(27,5,34,12,fill='#F8B650',outline='')
        if self.panel is not None and self.panel.winfo_exists():self.render()

    def post(self,kind,title,body,action=None):
        if kind=='Xong' and not self.opts['Báo hoàn tất']:return
        fresh=self.inbox.add(kind,title,body,action)
        if fresh and kind=='Lỗi' and self.opts['Âm báo lỗi']:self.ui.r.bell()
        self.paint()

    def scan(self):
        if self.busy:return
        self.busy=True
        self.summary='Đang kiểm tra trên máy…'
        self.paint()
        ui=self.ui
        defs=getattr(ui,'defaults',{}) or {}
        keys=getattr(ui,'keys',{}) or {}
        provider=defs.get('provider','Gemini')
        cloud=bool(keys.get(provider) and defs.get(provider))
        model=qwen.MODELS.get(defs.get('local_model'),'qwen3:8b')
        def done(rows):
            self.busy=False
            if rows is None:
                self.summary='Kiểm tra bị gián đoạn. Hãy thử lại.'
                self.paint();return
            self.inbox.missing=rows
            self.summary=time.strftime('%H:%M')+'   ·   '+str(len(rows))+' mục cần thiết lập, gồm cả tùy chọn'
            for item in self.inbox.events:
                if item['action']=='setup':item['read']=True
            required=[x[0] for x in rows if x[0] in ('ffmpeg','ffprobe','ffplay')]
            if required:self.post('Lỗi','Thiếu công cụ video',', '.join(required),'setup')
            else:self.paint()
        ui.job(lambda:checks(model,cloud),done,lambda _:done(None))

    def close(self):
        if self.panel is not None:self.panel.destroy()
        self.panel=None
    def toggle(self,event=None):
        if hasattr(self.ui,'open_system_center'):
            tab='notices' if self.inbox.unread()>0 else 'resources'
            self.ui.open_system_center(tab)
            return 'break'
        if self.panel is not None:
            self.close();return 'break'
        p=self.panel=tk.Toplevel(self.ui.r)
        p.title('TunVN  ·  Thông báo và thiết lập')
        p.transient(self.ui.r)
        x=max(0,self.icon.winfo_rootx()-420)
        y=max(0,min(self.icon.winfo_rooty()+38,p.winfo_screenheight()-455))
        p.geometry(f'480x400+{x}+{y}')
        p.minsize(440,350)
        p.protocol('WM_DELETE_WINDOW',self.close)
        p.bind('<Escape>',lambda _:self.close())
        self.render()
        return 'break'
    def render(self):
        p=self.panel;colors=self._colors()
        for child in p.winfo_children():child.destroy()
        bg=colors['BAR'];fg=colors['FG'];accent=colors['ACC']
        p.config(bg=bg)
        def row():
            f=tk.Frame(p,bg=bg);f.pack(fill='x',padx=12,pady=5);return f
        def button(parent,text,fn,active=False):
            w=tk.Button(parent,text=text,command=fn,bd=0,padx=8,pady=6,cursor='hand2',bg=colors['FIELD'] if active else bg,fg=accent if active else fg,activebackground=colors['HOVER'],activeforeground=fg)
            w.pack(side='left',padx=2);return w
        def switch(tab):
            self.mode=tab;self.render()
            if tab=='Chưa thiết lập':self.scan()
        tabs=row()
        for tab in ('Thông báo','Chưa thiết lập','Cài đặt'):
            title=tab
            if tab=='Chưa thiết lập':title+=f' ({len(self.inbox.missing)})'
            button(tabs,title,lambda t=tab:switch(t),self.mode==tab)
        if self.mode=='Cài đặt':
            def save(k=None,var=None):
                if k:self.opts[k]=var.get()
                try:
                    self.path.parent.mkdir(parents=True,exist_ok=True)
                    self.path.write_text(json.dumps({**self.opts,**self.defaults}),encoding='utf-8')
                except OSError:self.ui.status('Không thể lưu cài đặt thông báo.')
            def choice(title,values,current):
                f=row()
                tk.Label(f,text=title,width=15,anchor='w',bg=bg,fg=fg).pack(side='left')
                field=ttk.Combobox(f,values=list(values),state='readonly',width=29)
                field.set(current);field.pack(side='left')
                return field
            model=choice('Dịch mặc định',qwen.MODELS,self.defaults['local_model'])
            engine=choice('Kênh lồng tiếng',channels.VOICES,self.defaults['tts_engine'])
            voice=choice('Giọng mặc định',channels.VOICES[engine.get()],self.defaults['tts_voice'])
            def changed(e):
                if e.widget is engine:
                    voice.configure(values=channels.VOICES[engine.get()]);voice.current(0)
                self.defaults.update(local_model=model.get(),tts_engine=engine.get(),tts_voice=voice.get())
                self.ui.defaults.update(self.defaults);save()
            for field in (model,engine,voice):field.bind('<<ComboboxSelected>>',changed)
            self.variables=[]
            for k,v in self.opts.items():
                var=tk.BooleanVar(p,value=v);self.variables.append(var)
                tk.Checkbutton(row(),text=k,variable=var,command=lambda k=k,v=var:save(k,v),fg=fg,bg=bg,selectcolor=colors['FIELD'],activebackground=bg,activeforeground=accent).pack(side='left')
            tk.Label(row(),text='Lịch sử chỉ giữ trong phiên hiện tại, tối đa 100 thông báo.',bg=bg,fg=colors['DIM']).pack(anchor='w')
            return
        setup=self.mode=='Chưa thiết lập'
        items=self.inbox.missing if setup else self.inbox.events
        summary=self.summary if setup else f'{self.inbox.unread()} chưa đọc   ·   {len(items)} thông báo'
        tk.Label(row(),text=summary,fg=colors['DIM'],bg=bg).pack(anchor='w')
        foot=row();foot.pack_configure(side='bottom')
        desc=tk.Label(p,fg=fg,bg=bg,wraplength=415,anchor='w',justify='left',height=4)
        desc.pack(side='bottom',fill='x',padx=16)
        area=tk.Frame(p,bg=bg);area.pack(fill='both',expand=True,padx=14)
        lst=tk.Listbox(area,bg=colors['PANEL'],fg=fg,selectbackground=colors['FIELD'],selectforeground=accent,highlightthickness=0,bd=0,activestyle='none',exportselection=False,font=('Segoe UI',-13))
        scroll=ttk.Scrollbar(area,command=lst.yview);scroll.pack(side='right',fill='y')
        lst.configure(yscrollcommand=scroll.set);lst.pack(fill='both',expand=True)
        for i in items:
            if setup:line=i[0]+'    ·    '+i[1].split(' · ')[0]
            else:
                line=('    ' if i['read'] else '●  ')+time.strftime('%H:%M',time.localtime(i['time']))+'    '+i['kind']+'   '+i['title']
                if i['count']>1:line+='  ×'+str(i['count'])
            lst.insert('end',line)
        if not items:desc.config(text='Không còn mục cần thiết lập theo lần kiểm tra này.' if setup and not self.busy and self.summary[:1].isdigit() else 'Bấm Kiểm tra lại để rà soát.' if setup else 'Chưa có thông báo trong phiên này.')
        def current():
            return items[lst.curselection()[0]] if lst.curselection() and items else None
        def inspect(event=None):
            item=current()
            if not item:return
            desc.config(text=item[1] if setup else item['body'])
            act=item[2] if setup else item['action']
            action.config(text={'api':'Mở API','setup':'Thiết lập','folder':'Thư mục cài đặt','translate':'Mở Dịch','review':'Rà soát','queue':'Hàng đợi','ai_recovery':'Xem lỗi AI'}.get(act,'Đánh dấu đọc'))
        def execute():
            item=current()
            if not item:return
            act=item[2] if setup else item['action']
            if not setup:item['read']=True
            if act=='setup':self.mode='Chưa thiết lập'
            elif act=='folder':
                if os.name=='nt':os.startfile(str(channels.ROOT))
                else:desc.config(text=str(channels.ROOT))
                return
            elif act:
                self.close()
                {'api':lambda:self.ui.inspector('API'),'translate':lambda:self.ui.dialog('Dịch'),'review':self.ui.errors,'queue':self.ui.queue_view,'ai_recovery':lambda:self.ui.open_ai_recovery()}[act]()
            self.paint()
        action=button(foot,'Chi tiết',execute,True)
        if not items:action.config(state='disabled')
        if setup:
            button(foot,'Kiểm tra lại',self.scan).config(state='disabled' if self.busy else 'normal')
        else:
            button(foot,'Đọc tất cả',lambda:(self.inbox.acknowledge(),self.paint()))
            button(foot,'Xóa đã đọc',self.clear_read)
        button(foot,'Đóng',self.close)
        lst.bind('<<ListboxSelect>>',inspect)
        lst.bind('<Double-Button-1>',lambda e:execute())
        if items:lst.selection_set(0);inspect()
    def clear_read(self):
        self.inbox.events=[i for i in self.inbox.events if not i['read']]
        self.paint()

def explain(error):
    """Never forward raw request strings, filenames, credentials or dialogue to the inbox."""
    s=str(error).lower()
    if '429' in s:return 'Dịch vụ đang giới hạn yêu cầu hoặc đã hết hạn mức. Kiểm tra tài khoản trước khi thử lại.'
    if '401' in s or '403' in s:return 'Kiểm tra quyền truy cập, API key và ID model.'
    if 'ollama' in s or 'qwen' in s:return 'Kiểm tra Ollama và model Qwen3 trong Chưa thiết lập.'
    if 'permission' in s:return 'Không đủ quyền đọc hoặc ghi. Kiểm tra quyền truy cập và thư mục lưu.'
    if 'no space' in s:return 'Ổ đĩa không đủ chỗ. Chọn ổ khác hoặc giải phóng dung lượng.'
    if 'ffmpeg' in s or 'ffprobe' in s:return 'Kiểm tra bộ công cụ FFmpeg và định dạng tệp đầu vào.'
    if 'no such file' in s:return 'Không tìm thấy tệp. Kiểm tra lại nguồn media và công cụ đã cài.'
    if 'attributeerror' in s or 'has no attribute' in s:return 'Thiếu thành phần trong mã nguồn. Kiểm tra phiên bản ứng dụng và các module đi kèm.'
    return 'Tác vụ không hoàn tất. Kiểm tra nguồn, cấu hình và thông báo chi tiết ở cửa sổ tác vụ.'
