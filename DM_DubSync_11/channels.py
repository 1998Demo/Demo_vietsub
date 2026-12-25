import json,os,subprocess,sys,tempfile,wave,venv,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parent
MODELS=ROOT/'models'
VOICES={'piper':['vi_VN-vais1000-medium','vi_VN-vivos-x_low'],'kokoro':['diem_trinh','hung_thinh','mai_linh'],'vieneu':['Hải Đăng']}
PACKAGES={'piper':['piper-tts>=1.4,<2'],'kokoro':['git+https://github.com/iamdinhthuan/Kokoro-Vietnamese.git','soundfile'],'vieneu':['vieneu']}
def interpreter(k):
    if k not in VOICES:raise ValueError(k)
    return ROOT/'.tts'/k/('Scripts/python.exe' if os.name=='nt' else 'bin/python')

def install(k):
    py=interpreter(k)
    if not py.exists():venv.create(ROOT/'.tts'/k,with_pip=True)
    subprocess.run([str(py),'-m','pip','install',*PACKAGES[k]],check=True)
    if k=='piper':
        MODELS.mkdir(exist_ok=True)
        for v in VOICES[k]:
            subprocess.run([str(py),'-m','piper.download_voices','--download-dir',str(MODELS),v],check=True)

def build(k,v):
    if k=='piper':
        from piper import PiperVoice
        model=PiperVoice.load(str(MODELS/(v+'.onnx')))
        def say(text,path):
            with wave.open(str(path),'wb') as f:model.synthesize_wav(text,f)
    elif k=='kokoro':
        from kokoro_vietnamese import KokoroVietnamese
        import soundfile as sf
        model=KokoroVietnamese(device='cpu',voice=v)
        def say(text,path):
            audio,_=model.synthesize(text)
            sf.write(str(path),audio,24000)
    elif k=='vieneu':
        from vieneu import Vieneu
        model=Vieneu(backend='onnx')
        def say(text,path):
            model.save(model.infer(text,voice=v),str(path))
    else:raise ValueError(k)
    return say

def worker(k,folder):
    jobs=json.loads((folder/'jobs.json').read_text(encoding='utf8'))
    for v in dict.fromkeys(j['voice'] for j in jobs):
        say=build(k,v)
        for j in jobs:
            if j['voice']==v:
                i=int(j['id'])
                print('DM_TTS',i,flush=True)
                say(j['text'],folder/f'{i:04}.wav')
        del say

def jobs_for(project,k):
    import dialogue
    rows=project['rows']
    dialogue.check_ids(rows)
    if not rows or any(dialogue.needs(r) or not r['source'].strip() for r in rows):
        raise ValueError('Kiểm tra lời gốc, bản dịch và lời đọc trước khi ghép.')
    jobs=[]
    presets=project.get('local_voices',{}).get(k,{})
    for r in rows:
        v=presets.get(r['speaker']) or VOICES[k][0]
        if not isinstance(v,str) or not v.strip() or (k!='vieneu' and v not in VOICES[k]):
            raise ValueError('Kiểm tra giọng cho vai '+r['speaker'])
        jobs.append(dict(id=r['id'],voice=v,text=r['dub']))
    return jobs

def generate(k,jobs,folder,log):
    py=interpreter(k)
    if not py.exists():raise ValueError('Chạy Cai_TTS.cmd để cài '+k)
    (folder/'jobs.json').write_text(json.dumps(jobs,ensure_ascii=False),encoding='utf8')
    from collections import deque
    tail=deque(maxlen=8)
    with subprocess.Popen([str(py),'-u',str(ROOT/'channels.py'),'worker',k,str(folder)],
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8',errors='replace',
            env={**os.environ,'PYTHONUTF8':'1'},creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0)) as proc:
        for line in proc.stdout:
            if line.startswith('DM_TTS '):log(k+' · câu '+line.strip().split()[-1])
            else:tail.append(line[-200:])
        if proc.wait():raise RuntimeError(k+' · '+''.join(tail)[-850:])
    for j in jobs:
        if not (folder/("%04d.wav"%j['id'])).is_file():raise ValueError('Thiếu WAV ID '+str(j['id']))

def render(project,k,folder,video=None,log=print):
    import engine
    jobs=jobs_for(project,k)
    log('Đang nạp '+k+' · lần đầu có thể tải model')
    with tempfile.TemporaryDirectory() as tmp:
        import hashlib
        cache=Path(folder)/'TTS_cache'/k
        cache.mkdir(parents=True,exist_ok=True)
        pending=[]
        pairs=[]
        for j in jobs:
            key=json.dumps([k,j['voice'],j['text']],ensure_ascii=False).encode()
            target=cache/(hashlib.sha256(key).hexdigest()+'.wav')
            dest=Path(tmp)/("%04d.wav"%j['id'])
            if target.is_file():
                shutil.copyfile(target,dest)
            else:
                pending.append(j)
                pairs.append((dest,target))
        if pending:
            generate(k,pending,Path(tmp),log)
            for dest,target in pairs:
                engine.trim(engine.pcm(dest.read_bytes()))
                with tempfile.NamedTemporaryFile(dir=cache,delete=False) as f:
                    f.write(dest.read_bytes())
                os.replace(f.name,target)
        log(f'Đã dùng lại {len(jobs)-len(pending)} câu')
        return engine.render({**project,'tts_channel':k},folder,False,video,log,strict=True,wav_dir=Path(tmp))

if __name__=='__main__':
    action,k=sys.argv[1:3]
    if action=='worker':worker(k,Path(sys.argv[3]))
    elif action=='install':install(k)
    elif action=='test':
        with tempfile.TemporaryDirectory() as tmp:
            generate(k,[dict(id=1,voice=VOICES[k][0],text='Xin chào, đây là bản thử giọng tiếng Việt của DM Tool.')],Path(tmp),print)
            dest=ROOT/('Thu_'+k+'.wav')
            shutil.copyfile(Path(tmp)/'0001.wav',dest)
            print(dest)
    elif action=='voices' and k=='vieneu':
        from vieneu import Vieneu
        print(Vieneu(backend='onnx').list_preset_voices())

def panel(root,project,selected):
    import tkinter as tk
    from tkinter import ttk
    w=tk.Toplevel(root)
    w.title('DM Tool · Giọng theo vai')
    w.grab_set()
    tabs=ttk.Notebook(w)
    tabs.pack(fill='both',expand=True,padx=12,pady=10)
    options={}
    for k,voices in VOICES.items():
        frame=ttk.Frame(tabs,padding=10)
        tabs.add(frame,text=k.title())
        if k==selected:tabs.select(frame)
        state='Đã có môi trường' if interpreter(k).exists() else 'Chạy Cai_TTS.cmd để cài'
        ttk.Label(frame,text=state+' · CPU').pack(anchor='w')
        if k=='vieneu':ttk.Label(frame,text='Có thể gõ tên preset khác của VieNeu.').pack()
        options[k]={}
        for s in dict.fromkeys(r['speaker'] for r in project['rows']):
            line=ttk.Frame(frame)
            line.pack(fill='x',pady=3)
            ttk.Label(line,text='Vai '+s,width=16).pack(side='left')
            val=tk.StringVar(value=project.get('local_voices',{}).get(k,{}).get(s) or voices[0])
            options[k][s]=val
            ttk.Combobox(line,values=voices,textvariable=val,width=28,state='normal' if k=='vieneu' else 'readonly').pack()
    def apply():
        project['local_voices']={k:{s:v.get().strip() for s,v in d.items()} for k,d in options.items()}
        w.destroy()
    ttk.Button(w,text='Áp dụng giọng',command=apply).pack(pady=8)
