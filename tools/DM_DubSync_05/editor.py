import json, queue, threading, os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog as fd, messagebox as msg
import engine
import identity


def build(root, limited=False):
    root.title(identity.read()['name']+'  /  DubSync 0.5   •   Biên tập lời thoại')
    root.geometry(f'{min(1160,root.winfo_screenwidth()-24)}x{min(760,root.winfo_screenheight()-74)}')
    root.configure(bg='#101018')
    style=ttk.Style()
    style.theme_use('clam')
    style.configure('.',background='#191922',foreground='#f7f7ff',font=('Segoe UI',10))
    style.configure('Treeview',background='#12121b',fieldbackground='#12121b',rowheight=30)
    style.configure('TEntry',fieldbackground='#2c2c38',insertcolor='white')
    style.configure('TButton',padding=6)
    style.map('TButton',background=[('active','#cf1642')])
    style.map('Treeview',background=[('selected','#a31539')])
    proj=None
    current=None
    folder=Path.cwd()
    video=None
    online=tk.BooleanVar()
    visual=tk.BooleanVar()
    review_note=tk.StringVar()
    status=tk.StringVar(value='Mở SRT gốc hoặc session.json để bắt đầu')
    box=ttk.Frame(root)
    box.pack(fill='x',pady=8)
    tree=ttk.Treeview(root,columns=('id','speaker','time','source','subtitle','dub'),show='headings',selectmode='browse')
    for col,label,w in zip(tree['columns'],['ID','Vai','Bắt đầu','Gốc','Bản dịch','Lời đọc'],[45,65,115,240,280,280]):
        tree.heading(col,text=label)
        tree.column(col,width=w)
    tree.pack(fill='both',expand=True)
    yield 0.43
    form=ttk.Frame(root)
    form.pack(fill='x',pady=8)
    fields={}
    for j,(key,label) in enumerate([('speaker','Vai'),('listener','Người nghe'),('voice','Voice ID'),('mouth_start','Mở môi (ms)'),('mouth_end','Ngừng (ms)')]):
        group=ttk.Frame(form)
        group.grid(row=0,column=j,sticky='ew')
        form.columnconfigure(j,weight=1)
        ttk.Label(group,text=label).pack()
        fields[key]=ttk.Entry(group,width=14)
        fields[key].pack(fill='x')
    for j,(key,label) in enumerate([('source','Phụ đề gốc'),('subtitle','Bản dịch'),('dub','Lời đọc'),('context','Bối cảnh'),('relation','Xưng hô vai → người nghe')],1):
        ttk.Label(form,text=label).grid(row=j,column=0,sticky='w')
        t=tk.Text(form,height=2 if j<=3 else 1,bg='#252534',fg='white',insertbackground='white',font=('Segoe UI',11),wrap='word')
        t.grid(row=j,column=1,columnspan=4,sticky='ew')
        fields[key]=t
    yield 0.75
    def val(k):
        x=fields[k]
        return (x.get('1.0','end-1c') if isinstance(x,tk.Text) else x.get()).strip()
    def put(k,v):
        x=fields[k]
        a='1.0' if isinstance(x,tk.Text) else 0
        x.delete(a,'end')
        x.insert(a,str(v))
    def refresh():
        for i,r in enumerate(proj['rows']):
            data=(r['id'],r['speaker'],engine.stamp(r['start']),r['source'],r['subtitle'],r['dub'])
            if tree.exists(str(i)):
                tree.item(str(i),values=data)
            else:
                tree.insert('','end',iid=str(i),values=data)
    def show(i):
        nonlocal current
        current=i
        r=proj['rows'][i]
        info=r.get('review',{})
        review_note.set(' · '.join(filter(None,[info.get('note'),str(r.get('visual','')),info.get('warning')])))
        for k in fields:
            put(k,r.get(k,''))
        put('voice',proj['voices'].get(r['speaker'],''))
        put('relation',proj['relations'].get(r['speaker']+'>'+r['listener'],''))
        put('context',proj['context'])
    def commit():
        if current is None:
            return
        r=proj['rows'][current]
        new=r.copy()
        for k in ['speaker','listener','source','subtitle','dub']:
            new[k]=val(k)
        for k in ['mouth_start','mouth_end']:
            new.pop(k,None)
            if val(k):
                new[k]=int(val(k))
        if any(new.get(k)!=r.get(k) for k in ('speaker','listener','source','mouth_start','mouth_end')):
            new.pop('review',None)
            new.pop('visual',None)
        engine.window(new)
        if not new['source'] or not new['speaker']:
            raise ValueError('Cần phụ đề gốc và vai')
        if any(new[k]!=r[k] for k in ['subtitle','dub']):
            new['manual']=bool(new['subtitle'] or new['dub'])
            new['short']=''
        changed=(new['speaker'],new['listener'])!=(r['speaker'],r['listener'])
        if not changed:
            proj['voices'][new['speaker']]=val('voice')
            proj['relations'][new['speaker']+'>'+new['listener']]=val('relation')
        else:
            status.set('Đã đổi vai. Chọn lại câu để cấu hình giọng và xưng hô của vai mới.')
        proj['context']=val('context')
        r.update(new)
        refresh()
    def choose(e):
        if tree.selection():
            i=int(tree.selection()[0])
            if i!=current:
                try:
                    commit()
                    show(i)
                except Exception as exc:
                    if current is not None:
                        tree.selection_set(str(current))
                    msg.showerror('Kiểm tra câu',str(exc))
    tree.bind('<<TreeviewSelect>>',choose)
    def load():
        nonlocal folder,proj,current,video
        if proj and not msg.askyesno('Mở tệp','Thay phiên hiện tại? Hãy lưu trước nếu cần.'):
            return
        name=fd.askopenfilename(filetypes=[('SRT / JSON','*.srt *.json')])
        if not name:return
        p=Path(name)
        data=p.read_text(encoding='utf-8-sig')
        new=engine.parse(data) if p.suffix.lower()=='.srt' else json.loads(data)
        if not new['rows']:raise ValueError('Tệp trống')
        proj=new
        folder=p.parent
        video=None
        current=None
        tree.delete(*tree.get_children())
        refresh()
        show(0)
        tree.selection_set('0')
        status.set(str(folder))
    def save():
        if not proj:return
        commit()
        dest=fd.asksaveasfilename(defaultextension='.json',initialfile='session.json')
        if dest:Path(dest).write_text(json.dumps(proj,ensure_ascii=False,indent=2),encoding='utf-8')
    def glossary():
        if not proj:return
        name=fd.askopenfilename(filetypes=[('Từ điển','*.json')])
        if not name:return
        data=json.loads(Path(name).read_text(encoding='utf-8-sig'))
        if not isinstance(data,dict) or not all(isinstance(x,str) and x.strip() for pair in data.items() for x in pair):
            raise ValueError('Cần tệp JSON ánh xạ từ gốc sang tiếng Việt.')
        proj['glossary']=data
        status.set(f'Đã nạp {len(data)} thuật ngữ')
    def pick():
        nonlocal video
        old=video
        video=fd.askopenfilename(filetypes=[('Video','*.mp4 *.mov')]) or None
        if proj and video!=old:
            for r in proj['rows']:
                r.pop('visual',None)
                r.pop('review',None)
            review_note.set('')
        status.set(video or 'Chỉ xuất WAV')
    events=queue.Queue()
    def run(trans):
        if not proj:return
        if limited and (not trans or visual.get()):
            raise ValueError('Chế độ văn bản. Cài FFmpeg và ffprobe rồi mở lại để dùng âm thanh và rà hình.')
        commit()
        use_api=trans or online.get()
        inspect=trans and visual.get()
        if inspect and not video:raise ValueError('Chọn video trước khi rà hình.')
        notice='Gửi văn bản và ảnh trích từ video đến OpenAI, có thể tính phí theo từng nhóm câu.' if inspect else 'Gửi văn bản đến OpenAI, có thể tính phí cho dịch, tinh chỉnh và tạo lại giọng.'
        if use_api and not msg.askyesno('API',notice+' Tiếp tục?'):return
        root.attributes('-disabled',True) if os.name=='nt' else None
        overlay=tk.Toplevel(root)
        overlay.title('Đang xử lý')
        ttk.Label(overlay,textvariable=status,padding=24).pack()
        overlay.grab_set()
        overlay.protocol('WM_DELETE_WINDOW',lambda:None)
        def work():
            try:
                if trans:
                    import review
                    review.detailed(proj,video if inspect else None,lambda s:events.put(('log',s)))
                    result='Đã dịch. Kiểm tra lời đọc trước khi tạo giọng.'
                else:
                    result=str(engine.render(proj,folder,use_api,video,lambda s:events.put(('log',s))))
                events.put(('ok',result))
            except Exception as e:
                events.put(('error',str(e)))
        def poll():
            while not events.empty():
                kind,s=events.get()
                status.set(s)
                if kind!='log':
                    overlay.destroy()
                    if os.name=='nt':root.attributes('-disabled',False)
                    refresh()
                    show(current)
                    (msg.showerror if kind=='error' else msg.showinfo)('DM DubSync',s)
                    return
            root.after(100,poll)
        status.set('Đang xử lý…')
        threading.Thread(target=work,daemon=True).start()
        poll()
    def safe(action):
        try:action()
        except Exception as e:msg.showerror('Kiểm tra dữ liệu',str(e))
    def apply():
        if proj:
            commit()
            show(current)
    yield .88
    for name,fn in [('Mở SRT / JSON',load),('Từ điển',glossary),('Chọn video',pick),('Áp dụng',apply),('Lưu JSON',save),('Dịch + soát',lambda:run(True)),('Ghép giọng',lambda:run(False))]:
        ttk.Button(box,text=name,command=lambda f=fn:safe(f)).pack(side='left',padx=3)
    ttk.Checkbutton(box,text='Tạo TTS qua API',variable=online).pack(side='left')
    ttk.Checkbutton(box,text='Rà hình AI',variable=visual).pack(side='left')
    ttk.Label(root,textvariable=review_note,wraplength=1000).pack(fill='x')
    ttk.Label(root,textvariable=status).pack(fill='x')
    if limited:status.set('Chế độ văn bản · Cài FFmpeg và ffprobe để ghép giọng')
    root.protocol('WM_DELETE_WINDOW',lambda: root.destroy() if not proj or msg.askyesno('Thoát','Thoát phiên? Thay đổi chưa lưu sẽ mất.') else None)

