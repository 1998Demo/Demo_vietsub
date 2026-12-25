import json, queue, threading, os
from pathlib import Path
import tkinter as tk
from tkinter import ttk, filedialog as fd, messagebox as msg
import engine
import identity, dialogue


def build(root, limited=False):
    root.title(identity.read()['name']+'  /  DubSync 0.11   •   Biên tập lời thoại')
    root.geometry(f'{min(1300,root.winfo_screenwidth()-24)}x{min(840,root.winfo_screenheight()-74)}')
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
    text_data={}
    current=None
    folder=Path.cwd()
    video=None
    import channels
    labels={'WAV có sẵn':'wav','OpenAI API':'api','Piper CPU':'piper','Kokoro VI':'kokoro','VieNeu Turbo':'vieneu'}
    provider=tk.StringVar(value='WAV có sẵn')
    visual=tk.BooleanVar()
    review_note=tk.StringVar()
    status=tk.StringVar(value='Mở SRT gốc hoặc session.json để bắt đầu')
    box=ttk.Frame(root)
    box.pack(fill='x',pady=8)
    middle=ttk.Frame(root)
    screen=ttk.Frame(middle)
    screen.pack(side='right',fill='y',padx=4)
    tree=ttk.Treeview(middle,height=4,columns=('id','speaker','time','source','subtitle','dub'),show='headings',selectmode='browse')
    for col,label,w in zip(tree['columns'],['ID','Vai','Bắt đầu','Gốc','Bản dịch','Lời đọc'],[40,49,95,148,190,160]):
        tree.heading(col,text=label)
        tree.column(col,width=w,minwidth=32)
    tools=ttk.Frame(root)
    tools.pack(fill='x',pady=2)
    coverage=tk.StringVar()
    tree.tag_configure('missing',foreground='#ff9e89')
    tree.tag_configure('check',foreground='#ffd78c')
    scroll=ttk.Scrollbar(middle,command=tree.yview)
    scroll.pack(side='right',fill='y')
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(fill='both',expand=True)
    middle.pack(fill='both',expand=True)
    bar=ttk.Frame(root,padding=3)
    bar.pack(fill='x')
    yield 0.43
    form=ttk.Frame(root)
    form.pack(fill='x',pady=8)
    fields={}
    for j,(key,label) in enumerate([('speaker','Vai'),('listener','Người nghe'),('voice','Voice ID API'),('mouth_start','Mở môi (ms)'),('mouth_end','Ngừng (ms)')]):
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
    import inline_s2
    def live_context():
        return proj,current,video,val('subtitle')
    live=inline_s2.Bar(bar,screen,live_context)
    def edited(event):
        box=fields['subtitle']
        if not box.edit_modified():return
        box.edit_modified(False)
        if current is None or not proj:return
        row=proj['rows'][current]
        if inline_s2.edit(row,val('subtitle')):
            tree.set(str(current),'subtitle',row['subtitle'])
            coverage.set(dialogue.summary(proj['rows'])[:82])
            review_note.set('Đã cập nhật bản dịch. Lời đọc giữ nguyên.')
            if row['subtitle'] and not live.v['enabled'].get():live.v['enabled'].set(True)
            live.request()
    fields['subtitle'].bind('<<Modified>>',edited)
    def refresh():
        coverage.set(dialogue.summary(proj['rows'])[:82])
        flagged={x['id'] for x in dialogue.report(proj)}
        for i,r in enumerate(proj['rows']):
            tags=('missing',) if dialogue.needs(r) else ('check',) if r['id'] in flagged else ()
            data=(r['id'],r['speaker'],engine.stamp(r['start']),r['source'],r['subtitle'],r['dub'])
            if tree.exists(str(i)):
                tree.item(str(i),values=data,tags=tags)
            else:
                tree.insert('','end',iid=str(i),values=data,tags=tags)
    def show(i):
        nonlocal current
        current=i
        r=proj['rows'][i]
        info=r.get('review',{})
        review_note.set(' · '.join(filter(None,[*dialogue.warnings(r),info.get('note'),str(r.get('visual','')),info.get('warning')])))
        for k in fields:
            put(k,r.get(k,''))
        put('voice',proj['voices'].get(r['speaker'],''))
        put('relation',proj['relations'].get(r['speaker']+'>'+r['listener'],''))
        put('context',proj['context'])
        fields['subtitle'].edit_modified(False)
        live.load()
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
        if new['source']!=r['source'] and any(r[k] and new[k]==r[k] for k in ('subtitle','dub')):
            if not msg.askyesno('Đổi lời gốc','Xóa các ô dịch và lời đọc cũ chưa sửa của câu này để dịch bù?'):
                raise ValueError('Chưa áp dụng. Khôi phục lời gốc hoặc sửa cùng bản dịch và lời đọc.')
        if not changed:
            proj['voices'][new['speaker']]=val('voice')
            proj['relations'][new['speaker']+'>'+new['listener']]=val('relation')
        else:
            status.set('Đã đổi vai. Chọn lại câu để cấu hình giọng và xưng hô của vai mới.')
        proj['context']=val('context')
        if new['source']!=r['source']:
            for k in ('subtitle','dub'):
                if new[k]==r[k]:new[k]=''
            new['short']=''
            new['manual']=bool(new['subtitle'] or new['dub'])
        r.clear()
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
    def focus_translation(event):
        if tree.identify_column(event.x)=='#5' and tree.identify_region(event.x,event.y)=='cell':
            fields['subtitle'].focus_set()
            fields['subtitle'].mark_set('insert','end-1c')
            fields['subtitle'].see('insert')
    tree.bind('<ButtonRelease-1>',focus_translation)
    def load():
        nonlocal folder,proj,current,video,text_data
        if proj and not msg.askyesno('Mở tệp','Thay phiên hiện tại? Hãy lưu trước nếu cần.'):
            return
        name=fd.askopenfilename(filetypes=[('SRT / JSON','*.srt *.json')])
        if not name:return
        p=Path(name)
        data=p.read_text(encoding='utf-8-sig')
        new=engine.parse(data) if p.suffix.lower()=='.srt' else json.loads(data)
        if not new.get('rows') and 'styles' in new:
            text_data={k:new[k] for k in ('styles','title') if k in new}
            if proj:
                proj.update({k:new[k] for k in ('styles','title') if k in new})
            live.load()
            status.set('Đã nạp kiểu chữ')
            return
        if not new['rows']:raise ValueError('Tệp trống')
        if p.suffix.lower()=='.srt':
            new.update(text_data)
            if msg.askyesno('Nhập SRT','Đây là phụ đề tiếng Việt đã dịch?\nCó — Chép nội dung tệp vào S2 và lời đọc để chỉnh ngay.\nKhông — Nạp S1 để dịch từ tiếng gốc.'):
                import lettering
                lettering.from_translated_srt(new)
        proj=new
        text_data={}
        folder=p.parent
        video=None
        current=None
        tree.delete(*tree.get_children())
        refresh()
        show(0)
        tree.selection_set('0')
        status.set(str(folder))
    def save():
        if not proj and not text_data:return
        commit()
        dest=fd.asksaveasfilename(defaultextension='.json',initialfile='session.json')
        if dest:Path(dest).write_text(json.dumps(proj or text_data,ensure_ascii=False,indent=2),encoding='utf-8')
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
        live.request()
        status.set(video or 'Chỉ xuất WAV')
    events=queue.Queue()
    def compare():
        nonlocal current
        if not proj:return
        commit()
        name=fd.askopenfilename(filetypes=[('SRT cùng ngôn ngữ gốc','*.srt')])
        if not name:return
        ref=engine.parse(Path(name).read_text(encoding='utf-8-sig'))['rows']
        compare_rows(ref)
    def scan_video():
        import scan
        commit()
        scan.start(root,video,status,compare_rows)
    def compare_rows(ref):
        nonlocal proj,current,folder
        if not proj:
            proj=dict(rows=ref,relations={},glossary={},voices={},context='',**text_data)
            folder=Path(video).parent
            refresh()
            show(0)
            tree.selection_set('0')
            status.set('Kiểm tra lời nhận dạng, gán vai rồi chọn Dịch + soát.')
            return
        matches=dialogue.compare(proj['rows'],ref)
        if not matches:
            msg.showinfo('Đối chiếu','Không thấy khác biệt theo thời gian và văn bản.')
            return
        popup=tk.Toplevel(root)
        popup.title('Chỉ chọn câu thật sự thiếu · Kiểm tra mốc trước khi thêm')
        popup.grab_set()
        lb=tk.Listbox(popup,width=100,height=18,selectmode='multiple',exportselection=False,
                      bg='#161621',fg='white',selectbackground='#8f254a',font=('Segoe UI',11))
        for r,reason in matches:
            lb.insert('end',f"{engine.stamp(r['start'])} – {engine.stamp(r['end'])}   {reason}   "+r['source'].replace('\n',' / '))
        lb.pack(fill='both',expand=True)
        def add():
            nonlocal current
            selected=lb.curselection()
            if not selected:return
            if not msg.askyesno('Thêm câu','Giữ ID cũ và thêm các câu đã chọn? Câu trùng thời gian có thể chồng tiếng.',parent=popup):return
            n=sum(dialogue.insert(proj,matches[i][0]) for i in selected)
            current=None
            tree.delete(*tree.get_children())
            refresh()
            dest=next((i for i,r in enumerate(proj['rows']) if dialogue.needs(r)),0)
            show(dest)
            tree.selection_set(str(dest))
            tree.see(str(dest))
            popup.destroy()
            status.set(f'Đã thêm {n} câu. Gán vai, lưu JSON rồi chọn Dịch bù.')
        ttk.Button(popup,text='Thêm câu đã chọn',command=add).pack()
    def next_issue():
        if not proj:return
        commit()
        problems=dialogue.report(proj)
        if not problems:
            status.set('Chưa phát hiện lỗi theo quy tắc. Đối chiếu thêm SRT để kiểm tra nguồn.')
            return
        byid={x['id']:x['notes'] for x in problems}
        rows=proj['rows']
        for step in range(1,len(rows)+1):
            i=(current+step)%len(rows)
            if rows[i]['id'] in byid:
                tree.selection_set(str(i))
                tree.see(str(i))
                status.set(' · '.join(byid[rows[i]['id']]))
                break
    def run(trans,repair=False):
        if not proj:return
        if limited and (not trans or (visual.get() and not repair)):
            raise ValueError('Chế độ văn bản. Cài FFmpeg và ffprobe rồi mở lại để dùng âm thanh và rà hình.')
        commit()
        k=labels[provider.get()]
        use_api=trans or k=='api'
        if repair and not any(dialogue.needs(r) for r in proj['rows']):
            status.set('Không có ô trống hoặc sót chữ Hán. Hãy kiểm tra các câu nghi sai nghĩa.')
            return
        inspect=trans and visual.get() and not repair
        if inspect and not video:raise ValueError('Chọn video trước khi rà hình.')
        notice='Gửi văn bản và ảnh trích từ video đến OpenAI, có thể tính phí theo từng nhóm câu.' if inspect else 'Gửi văn bản đến OpenAI, có thể tính phí cho dịch, tinh chỉnh và tạo lại giọng.'
        if use_api and not msg.askyesno('API',notice+' Có thể thử lại tối đa 2 lần mỗi nhóm thiếu câu. Tiếp tục?'):return
        root.attributes('-disabled',True) if os.name=='nt' else None
        overlay=tk.Toplevel(root)
        overlay.title('Đang xử lý')
        ttk.Label(overlay,textvariable=status,padding=24).pack()
        overlay.grab_set()
        overlay.protocol('WM_DELETE_WINDOW',lambda:None)
        def work():
            try:
                if repair:
                    engine.translate(proj,engine.api,repair=True,log=lambda s:events.put(('log',s)))
                    result=dialogue.summary(proj['rows'])+' · Kiểm tra lại và lưu JSON.'
                elif trans:
                    import review
                    review.detailed(proj,video if inspect else None,lambda s:events.put(('log',s)))
                    result=dialogue.summary(proj['rows'])+' · Kiểm tra lại trước khi ghép.'
                elif k in channels.VOICES:
                    result=str(channels.render(proj,k,folder,video,lambda s:events.put(('log',s))))
                else:
                    result=str(engine.render(proj,folder,use_api,video,lambda s:events.put(('log',s)),strict=True))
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
    def open_text(key=None):
        import text_panel
        if key=='subtitle' and not proj:
            raise ValueError('Mở SRT gốc kèm bản dịch hoặc session.json trước. Chữ đã dính vào MP4 không phải lớp S2.')
        commit()
        def accept(data):
            nonlocal text_data
            if proj:
                proj.update(data)
                live.fonts.configure(values=inline_s2.families(root))
                refresh()
                if current is not None:show(current)
            else:
                text_data={k:data[k] for k in ('styles','title')}
            status.set('Đã áp dụng định dạng Text.')
        text_panel.open_panel(root,proj or text_data,video,current,accept,key)
    def apply():
        if proj:
            commit()
            show(current)
    for name,fn in [('S2 nâng cao',lambda:open_text('subtitle')),('T1 Text',lambda:open_text('title')),('Câu cần kiểm tra',next_issue),('Quét lời ZH',scan_video),('Đối chiếu SRT',compare),('Dịch bù',lambda:run(True,True))]:
        ttk.Button(tools,text=name,command=lambda f=fn:safe(f)).pack(side='left',padx=3)
    ttk.Label(tools,textvariable=coverage,width=22).pack(side='left')
    yield .88
    for name,fn in [('Mở SRT / JSON',load),('Từ điển',glossary),('Chọn video',pick),('Cập nhật vai',apply),('Lưu JSON',save),('Dịch + soát',lambda:run(True)),('Ghép giọng',lambda:run(False))]:
        ttk.Button(box,text=name,command=lambda f=fn:safe(f)).pack(side='left',padx=3)
    def presets():
        if not proj:raise ValueError('Mở SRT hoặc JSON trước.')
        commit()
        channels.panel(root,proj,labels[provider.get()])
    ttk.Combobox(box,textvariable=provider,values=list(labels),state='readonly',width=14).pack(side='left')
    ttk.Button(tools,text='Giọng theo vai',command=lambda:safe(presets)).pack(side='right')
    ttk.Checkbutton(box,text='Rà hình AI',variable=visual).pack(side='left')
    ttk.Label(root,textvariable=review_note,wraplength=1000).pack(fill='x')
    ttk.Label(root,textvariable=status).pack(fill='x')
    if limited:status.set('Chế độ văn bản · Cài FFmpeg và ffprobe để ghép giọng')
    live.load()
    root.protocol('WM_DELETE_WINDOW',lambda: root.destroy() if not (proj or text_data) or msg.askyesno('Thoát','Thoát phiên? Thay đổi chưa lưu sẽ mất.') else None)

