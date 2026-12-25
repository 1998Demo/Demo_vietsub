"""Local second transcript, no cloud upload."""
from pathlib import Path
import engine

def cues(segments):
    rows=[]
    def emit(a,b,text):
        a,b=round(a*1000),round(b*1000)
        if b>a>=0 and text.strip():
            rows.append(dict(id=len(rows)+1,start=a,end=b,source=text.strip(),
                speaker='A',listener='B',subtitle='',dub='',short='',manual=False))
    for seg in segments:
        words=getattr(seg,'words',None)
        if not words or ''.join(w.word for w in words).strip()!=seg.text.strip() or any(w.end<=w.start for w in words):
            emit(seg.start,seg.end,seg.text)
            continue
        group=[]
        for w in words:
            if group and (w.start-group[-1].end>=.35 or group[-1].word.rstrip().endswith(tuple('。！？!?'))):
                emit(group[0].start,group[-1].end,''.join(u.word for u in group))
                group=[]
            group.append(w)
        emit(group[0].start,group[-1].end,''.join(u.word for u in group))
    if not rows:raise ValueError('Không nhận dạng được lời. Kiểm tra track tiếng gốc.')
    return rows

def listen(video,model):
    try:from faster_whisper import WhisperModel
    except ImportError:raise ValueError('Cài faster-whisper theo hướng dẫn trong README.md') from None
    if not Path(model).is_dir():raise ValueError('Chọn thư mục mô hình cục bộ')
    decoder=WhisperModel(str(model),device='cpu',compute_type='int8',local_files_only=True)
    segments,_=decoder.transcribe(str(video),language='zh',beam_size=5,word_timestamps=True,
                                   vad_filter=False,condition_on_previous_text=False)
    return cues(segments)

def start(root,video,status,accept):
    import tkinter as tk
    from tkinter import ttk,filedialog,messagebox
    import threading,queue
    if not video:raise ValueError('Chọn video có tiếng Trung gốc trước.')
    default_model_dir = Path(__file__).resolve().parent.parent / 'models' / 'stt_whisper'
    init_dir = str(default_model_dir) if default_model_dir.is_dir() else None
    model=filedialog.askdirectory(title='Thư mục model faster-whisper đa ngôn ngữ', initialdir=init_dir)
    if not model:return
    q=queue.Queue()
    popup=tk.Toplevel(root)
    popup.title('Quét tiếng Trung')
    ttk.Label(popup,text='Đang nghe lại video trên máy…',padding=18).pack()
    bar=ttk.Progressbar(popup,mode='indeterminate')
    bar.pack(fill='x')
    bar.start()
    popup.grab_set()
    popup.protocol('WM_DELETE_WINDOW',lambda:None)
    def work():
        try:q.put(listen(video,model))
        except Exception as e:q.put(e)
    def poll():
        try:result=q.get_nowait()
        except queue.Empty:
            root.after(100,poll)
            return
        bar.stop()
        popup.destroy()
        try:
            if isinstance(result,Exception):raise result
            accept(result)
        except Exception as e:messagebox.showerror('Quét lời',str(e))
    threading.Thread(target=work,daemon=True).start()
    poll()
