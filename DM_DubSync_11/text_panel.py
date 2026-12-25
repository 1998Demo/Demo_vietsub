"""Edit a draft independently of the original cue text and voice script."""
import tkinter as tk
from tkinter import ttk, font, colorchooser, filedialog, messagebox
from copy import deepcopy
from pathlib import Path
import threading,queue,base64
import lettering as lt

def open_panel(root,project,video,current,save,initial_key=None):
    draft=deepcopy(project or {'rows':[]})
    draft.setdefault('styles',{})
    draft.setdefault('title',dict(title='',start=0,end=5000))
    rows=draft.setdefault('rows',[])
    dirty=False
    initial_key=(initial_key or 'subtitle') if rows else 'title'
    win=tk.Toplevel(root)
    win.title('DM Tool  /  Text   •   Định dạng chữ')
    win.configure(bg='#191922')
    style=ttk.Style(win)
    style.configure('DM.TCombobox',fieldbackground='#272735',foreground='#ffffff')
    style.map('DM.TCombobox',fieldbackground=[('readonly','#272735')],foreground=[('readonly','#ffffff')])
    style.configure('DM.TSpinbox',fieldbackground='#272735',foreground='#ffffff',insertcolor='#ffffff')
    win.transient(root)
    win.grab_set()
    left=ttk.Frame(win,padding=12)
    right=ttk.Frame(win,padding=12)
    left.grid(row=0,column=0,sticky='n')
    right.grid(row=0,column=1,sticky='n')
    active=tk.StringVar(value='title')
    preview_at=tk.StringVar(value='500')
    note=tk.StringVar()
    fields={}
    jobs=queue.Queue()
    pending=None
    busy=False
    version=0
    saving=False
    syncing=False
    layer=ttk.Frame(left)
    layer.pack(fill='x')
    heading=tk.StringVar()
    tk.Label(left,textvariable=heading,bg='#351124',fg='#ff91ac',pady=5).pack(fill='x',pady=3)
    titlebox=ttk.Frame(left)
    titlebox.pack(fill='x',pady=6)
    phrase=tk.Text(titlebox,height=3,width=35,bg='#101018',fg='white',insertbackground='white',wrap='word')
    phrase.pack(fill='x')
    begin=tk.StringVar()
    end=tk.StringVar()
    for label,v in [('Từ ms',begin),('Đến ms',end)]:
        ttk.Label(titlebox,text=label).pack(side='left')
        ttk.Entry(titlebox,width=9,textvariable=v).pack(side='left',padx=4)
    options=ttk.Frame(left)
    options.pack(fill='x')
    def var(k,flag=False):
        fields[k]=tk.BooleanVar() if flag else tk.StringVar()
        return fields[k]
    ttk.Checkbutton(options,text='Hiển thị lớp chữ',variable=var('enabled',True)).grid(row=0,columnspan=2,sticky='w')
    families=sorted({x for x in font.families(win) if x and not x.startswith('@') and ',' not in x})
    if lt.FONTDIR.exists():
        try:
            from fontTools.ttLib import TTFont
            for fp in lt.FONTDIR.glob('*'):
                if fp.suffix.lower() not in ('.ttf','.otf'):continue
                with TTFont(fp) as face:
                    name=face['name'].getBestFamilyName()
                    if name and name not in families:families.append(name)
        except Exception:pass
    for i,(key,label,values) in enumerate([('font','Phông chữ',families),('effect','Hiệu ứng',lt.EFFECTS),
        ('size','Cỡ chữ',(8,240)),('outline','Độ dày viền',(0,20)),('shadow','Bóng đổ',(0,20)),
        ('x','Ngang (%)',(0,100)),('y','Dọc (%)',(0,100))],1):
        ttk.Label(options,text=label).grid(row=i,column=0,sticky='w',pady=3)
        if isinstance(values,list):
            item=ttk.Combobox(options,style='DM.TCombobox',values=values,textvariable=var(key),width=23,state='readonly' if key=='effect' else 'normal')
        else:
            item=ttk.Spinbox(options,style='DM.TSpinbox',from_=values[0],to=values[1],textvariable=var(key),width=23)
        if key=='font':fontbox=item
        item.grid(row=i,column=1,sticky='ew')
    strip=ttk.Frame(left)
    strip.pack(pady=6)
    for k,name in [('bold','Đậm'),('italic','Nghiêng'),('underline','Gạch chân')]:
        ttk.Checkbutton(strip,text=name,variable=var(k,True)).pack(side='left')
    colors=ttk.Frame(left)
    colors.pack()
    def pick(k):
        result=colorchooser.askcolor(fields[k].get(),parent=win)[1]
        if result:fields[k].set(result)
    for k,label in [('color','Màu chữ'),('edge','Màu viền')]:
        var(k)
        ttk.Button(colors,text=label,command=lambda k=k:pick(k)).pack(side='left',padx=4)
    def load_font():
        path=filedialog.askopenfilename(parent=win,filetypes=[('TTF / OTF','*.ttf *.otf')])
        if not path:return
        try:
            name=lt.add_font(path)
            if name not in families:
                families.append(name)
                fontbox.configure(values=sorted(families))
            fields['font'].set(name)
        except Exception as exc:messagebox.showerror('Nạp phông',str(exc),parent=win)
    ttk.Button(left,text='Nạp phông từ tệp TTF / OTF',command=load_font).pack(pady=4)
    ttk.Label(right,text='PREVIEW    /    Khung hình tại mốc chọn').pack(anchor='w')
    canvas=tk.Canvas(right,width=512,height=310,bg='#08080e',highlightthickness=0)
    canvas.pack(pady=8)
    posbar=ttk.Frame(right)
    posbar.pack(fill='x')
    ttk.Label(posbar,text='Xem tại (ms)').pack(side='left')
    ttk.Spinbox(posbar,style='DM.TSpinbox',from_=0,to=86400000,increment=50,width=10,textvariable=preview_at).pack(side='left')
    for delta in [-100,100]:
        ttk.Button(posbar,text=f'{delta:+} ms',command=lambda d=delta:preview_at.set(max(0,int(preview_at.get() or 0)+d))).pack(side='left')
    ttk.Label(right,textvariable=note,wraplength=502).pack(anchor='w',pady=8)
    actions=ttk.Frame(right)
    actions.pack(fill='x')
    message=tk.StringVar()
    ttk.Label(right,textvariable=message,wraplength=500).pack(anchor='w')
    def capture():
        k=active.get()
        style={key:v.get() for key,v in fields.items()}
        if style['enabled'] and not style['font'].strip():
            raise ValueError('Chọn phông chữ.')
        draft['styles'][k]=style
        if k=='title':
            a,b=int(begin.get()),int(end.get())
            if not 0<=a<b:raise ValueError('Giờ kết thúc phải sau giờ bắt đầu.')
            draft['title']=dict(title=phrase.get('1.0','end-1c'),start=a,end=b)
        else:
            r=rows[current or 0]
            value=phrase.get('1.0','end-1c').strip()
            if value!=r[k]:
                if k=='source' and not value:raise ValueError('Không được xóa hết câu gốc.')
                r[k]=value
                r.pop('review',None)
                if k=='subtitle':
                    r['manual']=True
                    r['short']=''
        lt.script(draft,(1280,720))
    def spawn(kind,fn,serial):
        def run():
            try:jobs.put((serial,kind,fn(),None))
            except Exception as ex:jobs.put((serial,kind,None,str(ex)))
        threading.Thread(target=run,daemon=True).start()
    def launch():
        nonlocal busy,pending
        if busy or pending is None:return
        serial,snapshot,ms=pending
        pending=None
        busy=True
        spawn('image',lambda:lt.preview(snapshot,video,ms),serial)
    def poll():
        nonlocal busy,saving
        while not jobs.empty():
            serial,kind,data,error=jobs.get()
            if kind=='export':
                saving=False
                export_button.configure(state='normal')
                messagebox.showinfo('Xuất video',error or str(data),parent=win)
            else:
                busy=False
                if serial==version:
                    if error:
                        canvas.delete('all')
                        note.set('Kiểm tra FFmpeg và libass. '+error[:170])
                    else:
                        img=tk.PhotoImage(master=win,data=base64.b64encode(data).decode(),format='png')
                        canvas.image=img
                        canvas.delete('all')
                        canvas.create_image(256,155,image=img)
                        note.set('Bản xem trước tại '+preview_at.get()+' ms. Chọn ±100 ms để xem chuyển động.')
                launch()
        win.after(50,poll)
    def schedule(*_,auto=True):
        nonlocal version,pending,syncing,dirty
        if syncing:return
        if auto and _ and _[0]!=str(preview_at):
            dirty=True
            message.set('Có thay đổi chưa áp dụng.')
        version+=1
        pending=None
        if auto and _ and _[0]!=str(fields['enabled']) and _[0]!=str(preview_at):
            syncing=True
            fields['enabled'].set(True)
            syncing=False
        serial=version
        def later():
            nonlocal pending
            if serial!=version:return
            try:
                capture()
                if active.get()=='subtitle' and not phrase.get('1.0','end-1c').strip():
                    message.set('Câu này chưa có bản dịch. Nhập nội dung vào ô bên trái.')
                ms=max(0,int(preview_at.get()))
                pending=(serial,deepcopy(draft),ms)
                launch()
            except ValueError as exc:note.set(str(exc))
        win.after(180,later)
    def switch(key,initial=False):
        nonlocal syncing
        if not initial:
            try:capture()
            except ValueError as exc:
                note.set(str(exc));return
        syncing=True
        active.set(key)
        heading.set(lt.LABELS[key]+('  •  Toàn bộ hàng  /  Câu '+str(rows[current or 0]['id']) if key!='title' else '  •  Chữ tự do'))
        win.title('DM Tool   /   '+lt.LABELS[key]+'   •   '+('Chữ tự do' if key=='title' else 'Kiểu chữ toàn hàng, nội dung câu đang chọn'))
        for k,v in lt.resolve(draft,key).items():
            if k in fields:fields[k].set(v)
        phrase.configure(state='normal')
        message.set('Phông, cỡ và hiệu ứng áp dụng cho cả hàng. Nội dung chỉ đổi câu đang chọn.' if key!='title' else 'Chữ tự do độc lập với bản dịch.')

        phrase.delete('1.0','end')
        r=draft['title'] if key=='title' else rows[current or 0]
        phrase.insert('1.0',r[key])
        begin.set(r['start'])
        end.set(r['end'])
        if key!='title':
            for obj in titlebox.winfo_children()[1:]:
                if isinstance(obj,ttk.Entry):obj.configure(state='disabled')
        else:
            for obj in titlebox.winfo_children()[1:]:
                if isinstance(obj,ttk.Entry):obj.configure(state='normal')
        preview_at.set(r['start']+min(450,(r['end']-r['start'])//2))
        phrase.edit_modified(False)
        syncing=False
        schedule(auto=False)
    def typing(event):
        if phrase.edit_modified():
            phrase.edit_modified(False)
            schedule('text')
    def apply():
        nonlocal dirty
        try:
            capture()
            save(deepcopy(draft))
            dirty=False
            message.set('Đã áp dụng '+lt.LABELS[active.get()]+'. Lưu JSON để giữ kiểu chữ. SRT chỉ chứa văn bản.')
            return True
        except ValueError as exc:note.set(str(exc))
    def export_ass():
        if not apply():return
        dest=filedialog.asksaveasfilename(parent=win,defaultextension='.ass',filetypes=[('ASS','*.ass')],initialfile='DM_Text.ass')
        if not dest:return
        try:
            doc=lt.script(draft,lt.dimensions(video))
            if 'Dialogue: ' not in doc:raise ValueError('Bật lớp có nội dung trước.')
            Path(dest).write_text(doc,encoding='utf-8-sig')
            message.set('Đã xuất ASS có kiểu chữ. Máy phát cần có phông tương ứng.')
        except Exception as e:messagebox.showerror('ASS',str(e),parent=win)
    ttk.Button(actions,text='Xuất ASS',command=export_ass).pack(side='left')
    def export():
        nonlocal saving
        if not video:return note.set('Chọn video tại cửa sổ chính trước khi xuất.')
        if not apply():return
        dest=filedialog.asksaveasfilename(parent=win,defaultextension='.mp4',filetypes=[('MP4','*.mp4')],initialfile='Video_Text.mp4')
        if not dest:return
        snapshot=deepcopy(draft)
        saving=True
        export_button.configure(state='disabled')
        note.set('Đang xuất video có chữ, giữ âm thanh gốc…')
        spawn('export',lambda:lt.export(snapshot,video,dest),version)
    def close():
        if saving:return note.set('Đợi xuất video hoàn tất.')
        if dirty:
            answer=messagebox.askyesnocancel('Định dạng','Áp dụng thay đổi trước khi đóng?',parent=win)
            if answer is None or (answer and not apply()):return
        win.destroy()
    for k,label in lt.LABELS.items():
        ttk.Button(layer,text=label,command=lambda k=k:switch(k),state='normal' if k=='title' or rows else 'disabled').pack(side='left')
    ttk.Button(actions,text='Đóng',command=close).pack(side='left')
    export_button=ttk.Button(actions,text='Xuất MP4 · âm gốc',command=export)
    export_button.pack(side='right')
    ttk.Button(actions,text='Áp dụng',command=apply).pack(side='right',padx=5)
    for v in [*fields.values(),begin,end,preview_at]:v.trace_add('write',schedule)
    phrase.bind('<<Modified>>',typing)
    win.protocol('WM_DELETE_WINDOW',close)
    switch(initial_key,True)
    poll()
