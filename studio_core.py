"""Shared timeline model, FFmpeg graph and explicit AI jobs for DM Studio."""
import json, math, os, re, tempfile, subprocess, wave, uuid, shutil
from pathlib import Path
from fractions import Fraction
from urllib.request import Request,urlopen
from urllib.error import HTTPError
import lettering as L, engine as E, channels, dialogue
from copy import deepcopy

TRACKS={'T1':'Text','S1':'Chữ gốc','S2':'Bản dịch','V2':'Lớp phủ','C1':'Che sub','F1':'Bộ lọc','V1':'Video','A1':'Giọng AI','A2':'Âm gốc','A3':'Nhạc nền','A4':'Thoại gốc','A5':'Nhạc thêm'}
TEXT={'T1':'title','S1':'source','S2':'subtitle'}
def uid():return uuid.uuid4().hex[:12]
def clip(k,a,b,text='',**kw):
    style=L.default(TEXT.get(k,'title'))
    style.update(enabled=True)
    if k=='S2':style.update(color='#FFE344',size=48,outline=3)
    c=dict(id=uid(),k=k,a=int(a),b=int(b),text=text,style=style,vol=100,speed=1.,offset=0,role='A',dub='',pair='',x=15,y=76,w=70,h=13,power=0,opacity=100)
    c.update(kw)
    return c
def probe(path):
    j=json.loads(L.run(['ffprobe','-v','error','-show_streams','-show_format','-of','json',str(path)],timeout=20))
    v=next((s for s in j['streams'] if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
    audio=next((s for s in j['streams'] if s['codec_type']=='audio'),{})
    dur=round(float((v or {}).get('duration') or j['format'].get('duration',0))*1000)
    w,h=L.dimensions(path) if v else (0,0)
    fps=(v or {}).get('avg_frame_rate','0/1')
    return dict(file=str(Path(path).resolve()),dur=dur,w=w,h=h,fps=float(Fraction(fps)) if fps!='0/0' else 0,codec=(v or {}).get('codec_name',''),audio=audio.get('codec_name',''))
CANVAS_PRESETS={'9:16':(1080,1920),'16:9':(1920,1080)}
def canvas_dims(m):
    cw=int(m.get('canvas_w') or 0);ch=int(m.get('canvas_h') or 0)
    if cw>=2 and ch>=2:return cw,ch
    aspect=m.get('canvas_aspect')
    if aspect in CANVAS_PRESETS:return CANVAS_PRESETS[aspect]
    w=int(m.get('w') or 1920);h=int(m.get('h') or 1080)
    return (1080,1920) if h>w else (1920,1080)
def set_canvas_aspect(m,aspect):
    if aspect not in CANVAS_PRESETS:return
    cw,ch=CANVAS_PRESETS[aspect]
    m['canvas_aspect']=aspect;m['canvas_w']=cw;m['canvas_h']=ch
def new(path):
    m=probe(path)
    if not m['w'] or not m['dur']:raise ValueError('Cần video có thời lượng hợp lệ')
    aspect='9:16' if m['h']>m['w'] else '16:9'
    cw,ch=CANVAS_PRESETS[aspect]
    has_aud=bool(m['audio'])
    v1=clip(
        'V1',0,m['dur'],Path(path).name,
        file=m['file'],
        has_audio=has_aud,
        audio_linked=True,
        audio_detached=False,
        audio_offset=0,
        vol=100,muted=False,fadein=0,fadeout=0,
    )
    m.update(
        clips=[v1],
        hidden=['S1'],locked=[],context='',
        canvas_aspect=aspect,canvas_w=cw,canvas_h=ch,
        canvas_fit='fit',canvas_bg='#000000',
    )
    return m
def rows(data):
    result=[]
    for r in data['rows']:
        p=uid()
        for k,key in [('S1','source'),('S2','subtitle')]:
            if not r.get(key):continue
            c=clip(k,r['start'],r['end'],r[key],role=r.get('speaker','A'),pair=p,dub=r.get('dub','') if k=='S2' else '')
            c['manual']=bool(r.get('manual',False))
            c['style'].update(data.get('styles',{}).get(key,{}))
            result.append(c)
    return result
def subtitles(m,k):
    return sorted([x for x in m['clips'] if x['k']==k],key=lambda x:x['a'])

def show_translation(m):
    """Switch ONLY the two subtitle layers (hide S1, show S2), leaving all other tracks untouched."""
    if not any(c.get('k')=='S2' and (c.get('text') or '').strip() for c in m.get('clips',[])):
        return False
    m['hidden']=[k for k in m.get('hidden',[]) if k not in ('S1','S2')]+['S1']
    return True

def duplicate_sources(m):
    """For projects showing both S1 and S2, suppress ONLY S1 cues matching an S2 cue
    with identical (start, end) and normalized text (NFC, casefold, whitespace & trailing punct stripped)."""
    hid=m.get('hidden',[])
    if 'S1' in hid or 'S2' in hid:
        return set()
    import unicodedata
    def _sig(c):
        txt=unicodedata.normalize('NFC',str(c.get('text') or '')).casefold()
        return int(c.get('a',0)),int(c.get('b',0)),''.join(txt.split()).rstrip('.!?…。！？')
    translated={_sig(c) for c in m.get('clips',[]) if c.get('k')=='S2' and (c.get('text') or '').strip()}
    return {c['id'] for c in m.get('clips',[]) if c.get('k')=='S1' and _sig(c) in translated}

def ass(m,target_dims=None):
    suppressed=duplicate_sources(m)
    headers={}; events=[];template=''
    base_w,base_h=canvas_dims(m)
    out_w,out_h=target_dims if (target_dims and min(target_dims)>0) else (base_w,base_h)
    res_scale=min(float(out_w)/max(1.0,float(base_w)),float(out_h)/max(1.0,float(base_h)))
    for c in sorted(m['clips'],key=lambda x: {'S1':0,'S2':1,'T1':2}.get(x['k'],3)):
        k=c['k']
        if k not in TEXT or k in m['hidden'] or c.get('id') in suppressed or not c['text'].strip():continue
        key=TEXT[k];s=dict(c['style'],enabled=True)
        # Render subtitles & vector text directly at output resolution (e.g. 8K 4320x7680 §12!)
        if abs(res_scale-1.0)>0.02:
            s['size']=max(8,min(600,int(round(float(s.get('size',48))*res_scale))))
            s['outline']=max(0,min(60,int(round(float(s.get('outline',4))*res_scale))))
            s['shadow']=max(0,min(60,int(round(float(s.get('shadow',2))*res_scale))))
        name='s'+str(len(headers))
        row={key:c['text'],'start':c['a'],'end':c['b']}
        data={'rows':[row],'title':row,'styles':{key:s}}
        part=L.script(data,(out_w,out_h))
        template=part.partition('\nStyle: ')[0]+'\n'
        for line in part.splitlines():
            if line.startswith('Style: '):headers[name]=line.replace('Style: '+key+',','Style: '+name+',')
            if line.startswith('Dialogue: '):events.append(line.replace(','+key+',',','+name+',',1))
    if not events:return ''
    return template+'\n'.join(headers.values())+'\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'+'\n'.join(events)+'\n'
def inside(c):return f"enable='gte(t,{c['a']/1000})*lt(t,{c['b']/1000})'"
def base():return ['ffmpeg','-nostdin','-v','error','-filter_complex_threads','2']
def transform(c,W,H):
    z=L.number(c.get('zoom',100),100,250)/100
    result=''
    if z>1:
        w=max(2,round(W/z/2)*2);h=max(2,round(H/z/2)*2)
        x=round((W-w)*L.number(c.get('panx',50),0,100)/100)
        y=round((H-h)*L.number(c.get('pany',50),0,100)/100)
        result+=f',crop={w}:{h}:{x}:{y},scale={W}:{H},setsar=1'
    if c.get('mirror'):result+=',hflip'
    light=L.number(c.get('light',0),-80,80)
    contrast=L.number(c.get('contrast',100),0,200)
    sat=L.number(c.get('sat',100),0,250)
    if (light,contrast,sat)!=(0,100,100):
        result+=f',eq=brightness={light/100}:contrast={contrast/100}:saturation={sat/100}'
    return result

def _fit_to_canvas_filter(src_w,src_h,W,H,fit_mode='fit',bg_hex='#000000',tag='src0'):
    """Map source (src_w x src_h) into canvas (W x H) preserving aspect ratio with sharp Lanczos scaling."""
    same_ar=src_w>0 and src_h>0 and abs((src_w/src_h)-(W/H))<0.015
    if same_ar:
        return f'scale={W}:{H}:flags=lanczos,setsar=1'
    if fit_mode=='fill':
        return f'scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1'
    if fit_mode=='blur_bg':
        return (
            f'split[{tag}_b][{tag}_f];'
            f'[{tag}_b]scale={W}:{H}:force_original_aspect_ratio=increase:flags=bicubic,crop={W}:{H},gblur=sigma=22,setsar=1[{tag}_bg];'
            f'[{tag}_f]scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1[{tag}_fg];'
            f'[{tag}_bg][{tag}_fg]overlay=(W-w)/2:(H-h)/2'
        )
    col=(bg_hex or '#000000').lstrip('#')
    if len(col)!=6:col='000000'
    return f'scale={W}:{H}:force_original_aspect_ratio=decrease:flags=lanczos,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=0x{col},setsar=1'

def video(m,d,start=0,size=None,fps=None,hwaccel_args=None,source_override=None,fast_seek=False,include_subtitles=True,exact_size=False,upscale_post_filter=''):
    src_file=source_override or m['file']
    seek_flags=['-noaccurate_seek'] if fast_seek else []
    hw_flags=list(hwaccel_args) if hwaccel_args else []
    args=base()+hw_flags+seek_flags+['-ss',str(start/1000),'-i',src_file]
    cw,ch=canvas_dims(m)
    if exact_size and size:
        W,H=[max(2,int(z)//2*2) for z in size]
    else:
        scale=min(size[0]/cw,size[1]/ch) if size else 1.0
        W,H=[max(2,round(z*scale/2)*2) for z in (cw,ch)]
    fit_mode=m.get('canvas_fit','fit')
    bg_hex=m.get('canvas_bg','#000000')
    fit_flt=_fit_to_canvas_filter(m.get('w',cw),m.get('h',ch),W,H,fit_mode,bg_hex,'c0')
    g=f'[0:v:0]setpts=PTS-STARTPTS+{start}/1000/TB,{fit_flt}'
    n=0
    clips=subtitles(m,'V1')
    is_single_plain=(
        len(clips)==1
        and (clips[0]['a'],clips[0]['b'],clips[0]['offset'])==(0,m['dur'],0)
        and abs(float(clips[0].get('speed',1.0))-1.0)<0.01
        and not clips[0].get('freeze')
    )
    if not is_single_plain:
        g+=',drawbox=color=black:t=fill'
        for c in clips:
            if c['b']<=start:continue
            a=max(start,c['a']);dur_s=max(0.01,(c['b']-a)/1000)
            spd=max(0.25,min(4.0,float(c.get('speed',1.0))))
            n+=1
            if c.get('freeze') and c.get('freeze_img') and Path(c['freeze_img']).is_file():
                args+=['-loop','1','-t',str(dur_s),'-i',c['freeze_img']]
                pfit=_fit_to_canvas_filter(cw,ch,W,H,fit_mode,bg_hex,f'c{n}')
                g+=f"[bgv{n}];[{n}:v:0]{pfit}{transform(c,W,H)},setpts=PTS-STARTPTS+{a}/1000/TB[part{n}];[bgv{n}][part{n}]overlay=eof_action=pass:{inside(c)}"
            else:
                pos=c['offset']+round((a-c['a'])*spd)
                if pos>=m['dur'] and not c.get('file'):continue
                clip_src=c.get('file') or src_file
                src_dur_s=dur_s*spd
                args+=hw_flags+['-ss',str(pos/1000),'-t',str(src_dur_s),'-i',clip_src]
                pfit=_fit_to_canvas_filter(m.get('w',cw),m.get('h',ch),W,H,fit_mode,bg_hex,f'c{n}')
                spd_flt=f',setpts=(PTS-STARTPTS)/{spd:.4f}+{a}/1000/TB' if abs(spd-1.0)>=0.01 else f',setpts=PTS-STARTPTS+{a}/1000/TB'
                g+=f"[bgv{n}];[{n}:v:0]{pfit}{transform(c,W,H)}{spd_flt}[part{n}];[bgv{n}][part{n}]overlay=eof_action=pass:{inside(c)}"
    else:g+=transform(clips[0],W,H)
    if upscale_post_filter:
        g+=','+upscale_post_filter.lstrip(',')
    if fps:g+=f',fps={fps}'
    # Unified 1:1 Realtime Color Grading -> FFmpeg lut3d (applied BEFORE Blur, Logos & Subtitles §23!)
    cg=m.get('color_grade')
    if cg:
        try:
            import color_engine as CE
            g+=CE.build_ffmpeg_color_filters(cg,d)
        except Exception:
            pass
    for k in ['F1','C1','V2']:
        if k in m['hidden']:continue
        for i,c in enumerate(subtitles(m,k)):
            if c['b']<=start:continue
            x,y,r,t=[round(c[key]*z/100) for key,z in zip('xywh',(W,H,W,H))]
            en=inside(c)
            if k=='F1':
                g+=f",eq=brightness={c['power']/100}:contrast={c.get('contrast',100)/100}:saturation={c.get('sat',100)/100}:{en}"
                if c.get('lut'):
                    shutil.copyfile(c['lut'],Path(d,f'l{i}.cube'))
                    g+=f',lut3d=l{i}.cube:{en}'
            if k=='C1':
                if c.get('enabled',True) and min(W-x,H-y,r,t)>6:
                    import blur_engine as BE
                    n_box=[n]
                    ex_args,frag=BE.build_ffmpeg_blur_filter(c,i,W,H,d,en,n_box)
                    if frag:
                        n=n_box[0]
                        args+=ex_args
                        g+=frag
                elif not c.get('blur') and c.get('enabled',True):
                    g+=f",drawbox=x={x}:y={y}:w={r}:h={t}:color=black@{c.get('opacity',100)/100}:t=fill:{en}"
            if k=='V2':
                n+=1
                args+=['-i',c['file']]
                g+=f"[base{n}];[{n}:v]scale={max(2,r)}:-2,format=rgba,colorchannelmixer=aa={c['opacity']/100}[logo{n}];[base{n}][logo{n}]overlay={x}:{y}:{en}"
    if include_subtitles:
        sub=ass(m,target_dims=(W,H))
        if sub:
            Path(d,'text.ass').write_text(sub,encoding='utf8')
            g+=','+L.font_filter(d)
    g+=',setpts=PTS-STARTPTS[v]'
    return args,g,W,H
def mix_command(m,d,start=0,end=None):
    import bgm_stem_manager as BSM
    end=m['dur'] if end is None else min(end,m['dur'])
    if end<=start:return None
    hidden=set(m.get('hidden',[]))
    mx=BSM.ensure_mixer_schema(m.get('audio_mixer'))
    gains=BSM.resolve_effective_mixer_gains(m)
    # Independent audio clips (A1..A5) overlapping [start, end)
    aud_clips=[
        c for c in m.get('clips',[])
        if c['k'].startswith('A') and c['k'] not in hidden and not c.get('muted')
        and c['b']>start and c['a']<end and c.get('vol',100)>0
    ]
    # Virtual separated stems fallback if `audio_mixer` holds separated files without explicit A3/A4 clips yet
    if gains['separated']:
        bgm_f=mx.get('bgm_file','')
        if bgm_f and gains['bgm']>0.0005 and 'A3' not in hidden and not any(c['k']=='A3' for c in aud_clips) and Path(bgm_f).is_file():
            aud_clips.append({'k':'A3','a':0,'b':m['dur'],'file':bgm_f,'vol':100,'speed':1.0,'offset':0})
        voc_f=mx.get('vocals_file','')
        if voc_f and gains['vocals']>0.0005 and 'A4' not in hidden and not any(c['k']=='A4' for c in aud_clips) and Path(voc_f).is_file():
            aud_clips.append({'k':'A4','a':0,'b':m['dur'],'file':voc_f,'vol':100,'speed':1.0,'offset':0})
    # Embedded original audio on V1 clips overlapping [start, end) — ONLY when `orig` routing gain > 0
    emb_clips=[]
    if m.get('audio') and 'V1' not in hidden and 'V1_AUDIO' not in hidden and gains['orig']>0.0005:
        a2_ranges=[(c['a'],c['b']) for c in aud_clips if c['k']=='A2']
        for c in m.get('clips',[]):
            if c['k']!='V1' or c.get('freeze') or c.get('muted') or c.get('audio_detached') or c.get('vol',100)<=0:
                continue
            if c['b']<=start or c['a']>=end:continue
            if any(a0<=c['a']+5 and b0>=c['b']-5 for a0,b0 in a2_ranges):
                continue
            emb_clips.append(c)
    active=aud_clips+emb_clips
    if not active:return None
    ch_gain_map={
        'A1':gains['dub'],
        'A2':gains['orig'],
        'V1':gains['orig'],
        'A3':gains['bgm'],
        'A4':gains['vocals'],
        'A5':gains['extra_bgm'],
    }
    args=base(); graph=[]; dub_labels=[]; bed_labels=[]; fg_labels=[]; in_idx=0
    for c in active:
        ch_mult=ch_gain_map.get(c['k'],gains['orig'])
        eff_vol=(float(c.get('vol',100))/100.0)*ch_mult
        if eff_vol<=0.0005:continue
        src_path=c.get('file') or m.get('file','')
        if not src_path or not Path(src_path).is_file():continue
        speed=max(0.5,min(2.0,float(c.get('speed',1.0))))
        aud_off=int(c.get('audio_offset',0)) if c['k']=='V1' else 0
        offset=max(0.0,(int(c.get('offset',0))+aud_off+max(0,start-c['a'])*speed)/1000.0)
        length=(min(c['b'],end)-max(start,c['a']))/1000.0
        if length<=0:continue
        args+=['-ss',f'{offset:.3f}','-i',src_path]
        total=(c['b']-c['a'])/1000.0
        elapsed=max(0,start-c['a'])/1000.0
        fx=''
        fi=min(total,L.number(c.get('fadein',0),0,5000)/1000.0)
        fo=min(total,L.number(c.get('fadeout',0),0,5000)/1000.0)
        if fi or fo:
            fx=f',asetpts=PTS+{elapsed}/TB'
            if fi:fx+=f',afade=t=in:st=0:d={fi}'
            if fo:fx+=f',afade=t=out:st={max(0,total-fo)}:d={fo}'
            fx+=',asetpts=PTS-STARTPTS'
        pan_val=max(-100.0,min(100.0,float(c.get('pan',0.0) or 0.0)))
        pan_flt=''
        if abs(pan_val)>=1.0:
            lg=min(1.0,1.0-max(0.0,pan_val)/100.0)
            rg=min(1.0,1.0+min(0.0,pan_val)/100.0)
            pan_flt=f',pan=stereo|c0={lg:.3f}*c0|c1={rg:.3f}*c1'
        spd_flt=f',atempo={speed:.4f}' if abs(speed-1.0)>=0.01 else ''
        lbl=f'[a{in_idx}]'
        graph.append(
            f"[{in_idx}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
            f"asetpts=PTS-STARTPTS{spd_flt},atrim=duration={length:.3f},"
            f"volume={eff_vol:.4f}{pan_flt}{fx},adelay={max(0,c['a']-start)}:all=1{lbl}"
        )
        if c['k']=='A1':
            dub_labels.append(lbl)
        elif c['k']=='A4':
            fg_labels.append(lbl)
        else:
            bed_labels.append(lbl)
        in_idx+=1
    if in_idx==0:return None
    dur_s=(end-start)/1000.0
    lim_flt=',alimiter=limit=0.95:latency=1' if mx.get('anti_clip',True) else ''
    use_duck=bool(mx.get('ducking',True)) and bool(dub_labels) and bool(bed_labels)
    if use_duck:
        # Smart Audio Ducking (-6 dB default, Attack 60ms, Release 450ms — NEVER mutes BGM completely, §08!)
        duck_db=abs(float(mx.get('duck_db',-6.0) or 6.0))
        ratio=max(1.2,min(8.0,1.0+duck_db/5.0))
        atk=max(10,min(500,int(mx.get('duck_attack_ms',60) or 60)))
        rel=max(50,min(2000,int(mx.get('duck_release_ms',450) or 450)))
        if len(dub_labels)==1:
            graph.append(f"{dub_labels[0]}asplit=2[dub_sc][dub_mix]")
        else:
            graph.append(''.join(dub_labels)+f"amix=inputs={len(dub_labels)}:normalize=0,asplit=2[dub_sc][dub_mix]")
        if len(bed_labels)==1:
            bed_tag=bed_labels[0]
        else:
            graph.append(''.join(bed_labels)+f"amix=inputs={len(bed_labels)}:normalize=0[bed_raw]")
            bed_tag='[bed_raw]'
        graph.append(f"{bed_tag}[dub_sc]sidechaincompress=threshold=0.035:ratio={ratio:.2f}:attack={atk}:release={rel}:makeup=1[bed_duck]")
        mix_ins=['[dub_mix]','[bed_duck]']+fg_labels
        graph.append(''.join(mix_ins)+f"amix=inputs={len(mix_ins)}:normalize=0{lim_flt},apad,atrim=duration={dur_s:.3f}[out]")
    else:
        all_lbls=dub_labels+bed_labels+fg_labels
        if len(all_lbls)==1:
            graph.append(f"{all_lbls[0]}anull{lim_flt},apad,atrim=duration={dur_s:.3f}[out]")
        else:
            graph.append(''.join(all_lbls)+f"amix=inputs={len(all_lbls)}:normalize=0{lim_flt},apad,atrim=duration={dur_s:.3f}[out]")
    Path(d,'mix.txt').write_text(';'.join(graph),encoding='utf8')
    return args+['-/filter_complex','mix.txt','-map','[out]','-ar','48000','-ac','2']

def audio_blocks(m,d,start,spawn,current):
    """Stream exact-length stereo 48kHz s16le PCM blocks (1s startup block, then 5s chunks; 0 FFmpeg calls for silent gaps)."""
    first=True
    while current() and start<m['dur']:
        end=min(m['dur'],start+1000 if first else start+5000)
        size=(end*48000//1000-start*48000//1000)*4
        args=mix_command(m,d,start,end)
        pcm=b''
        if args:
            with spawn(args+['-ar','48000','-f','s16le','pipe:1'],cwd=d,
                       stdout=subprocess.PIPE,stderr=subprocess.PIPE) as child:
                try:pcm,err=child.communicate(timeout=15)
                except subprocess.TimeoutExpired:
                    child.kill();child.communicate()
                    raise ValueError('Quá thời gian trộn âm thanh xem trước')
                if not current():return
                if child.returncode or not pcm:
                    raise ValueError(err.decode(errors='replace')[-240:] or 'Thiếu âm thanh xem trước')
        yield pcm[:size].ljust(size,b'\0')
        first=False
        start=end

def mix(m,d,start=0):
    args=mix_command(m,d,start)
    if not args:return None
    p=Path(d,'mix.wav')
    L.run(args+[str(p)],d)
    return p
def export(m,dest,res=0,fps=None,crf=19):
    if Path(dest).exists():raise ValueError('Chọn tên đầu ra mới')
    if 'V1' in m['hidden']:raise ValueError('Bật V1 trước khi xuất')
    if 'S2' not in m['hidden'] and any(bad(c['text']) for c in subtitles(m,'S2')):raise ValueError('Kiểm tra câu S2 trống hoặc chứa JSON')
    if 'A1' not in m['hidden'] and any(c.get('obsolete') or c['b']>m['dur'] for c in subtitles(m,'A1')):raise ValueError('Kiểm tra giọng cũ hoặc vượt thời lượng')
    with tempfile.TemporaryDirectory() as d:
        args,g,*_=video(m,d,size=(res,res*10) if res and m['w']<m['h'] else (res*10,res) if res else None,fps=fps)
        Path(d,'vgraph.txt').write_text(g,encoding='utf8')
        sound=mix(m,d)
        if sound:
            index=args.count('-i');args+=['-i',str(sound)]
        args+=['-/filter_complex','vgraph.txt','-map','[v]']
        if sound:args+=['-map',f'{index}:a','-c:a','aac','-b:a','256k','-ar','48000','-ac','2']
        out=Path(d,'output.mp4')
        L.run(args+['-c:v','libx264','-crf',str(crf),'-preset','veryfast','-pix_fmt','yuv420p','-movflags','+faststart',str(out)],d)
        checked=probe(out)
        if not checked['w'] or (sound and not checked['audio']):raise ValueError('Kiểm tra MP4 thất bại')
        if sound:
            import audio_health as _AH
            a_rep=_AH.check_exported_mp4_audio(out)
            if not a_rep.ok:
                raise ValueError(f'Âm thanh video xuất lỗi ({a_rep.error_code}): {a_rep.error_msg}')
        with open(dest,'xb') as f, out.open('rb') as src:shutil.copyfileobj(src,f)
    return checked
def bad(s):
    return not isinstance(s,str) or not s.strip() or bool(re.search(r'^\s*[\[{]|"(items|translated_text|dubbing_text|cue_id)"\s*:|^\s*'+'```',s))
_HTTP_SESSION=None
def _get_http_session():
    global _HTTP_SESSION
    if _HTTP_SESSION is None:
        try:
            import requests
            from requests.adapters import HTTPAdapter
            s=requests.Session()
            ad=HTTPAdapter(pool_connections=6,pool_maxsize=12)
            s.mount('https://',ad);s.mount('http://',ad)
            _HTTP_SESSION=s
        except Exception:
            _HTTP_SESSION=False
    return _HTTP_SESSION or None

def ask(provider,model,key,system,payload):
    if not key or not re.fullmatch(r'[A-Za-z0-9_.-]+',model):raise ValueError('Kiểm tra key và ID model')
    text=json.dumps(payload,ensure_ascii=False)
    headers={'Content-Type':'application/json'}
    if provider=='Gemini':
        url='https://generativelanguage.googleapis.com/v1beta/models/'+model+':generateContent'
        headers['x-goog-api-key']=key
        body=dict(system_instruction={'parts':[dict(text=system)]},contents=[dict(parts=[dict(text=text)])],generationConfig=dict(responseMimeType='application/json'))
    else:
        url='https://api.openai.com/v1/chat/completions'
        headers['Authorization']='Bearer '+key
        body=dict(model=model,response_format={'type':'json_object'},messages=[dict(role='system',content=system),dict(role='user',content=text)])
    sess=_get_http_session()
    if sess is not None:
        r=sess.post(url,json=body,headers=headers,timeout=90)
        if r.status_code>=400:raise ValueError(f'{provider} HTTP {r.status_code} · kiểm tra model, quyền, hạn mức hoặc tốc độ. Đã dừng.')
        j=r.json()
    else:
        try:
            with urlopen(Request(url,json.dumps(body).encode(),headers),timeout=90) as r:j=json.load(r)
        except HTTPError as e:raise ValueError(f'{provider} HTTP {e.code} · kiểm tra model, quyền, hạn mức hoặc tốc độ. Đã dừng.') from None
    try:
        raw=j['candidates'][0]['content']['parts'][-1]['text'] if provider=='Gemini' else j['choices'][0]['message']['content']
        return json.loads(raw)
    except (KeyError,IndexError,ValueError,TypeError):raise ValueError('Phản hồi không hợp lệ. Giữ nguyên dữ liệu.') from None
def collect(j,targets):
    items=j.get('lines',j.get('items',[])) if isinstance(j,dict) else []
    ok={};seen=set()
    for row in items if isinstance(items,list) else []:
        if not isinstance(row,dict):continue
        i=row.get('id')
        if not isinstance(i,str) or i not in targets:continue
        if i in seen:ok.pop(i,None);continue
        seen.add(i)
        s=row.get('subtitle',row.get('translated_text'))
        a=row.get('dub',row.get('dubbing_text',s))
        if not any(bad(v) or dialogue.invalid(v,'') for v in [s,a]):ok[i]=(s.strip(),a.strip())
    return ok
def tts(targets,k,voice,out,log):
    out.mkdir(parents=True,exist_ok=True)
    jobs=[]
    for i,c in enumerate(targets,1):
        s=c['dub'] or c['text']
        if bad(s) or dialogue.invalid(s,''):raise ValueError('Lời đọc không hợp lệ tại '+E.stamp(c['a']))
        jobs.append(dict(id=i,text=s,voice=voice))
    import hashlib
    cache=out.parent/'cache'/k
    cache.mkdir(parents=True,exist_ok=True)
    paths={};missing=[]
    for job in jobs:
        key=hashlib.sha256((voice+'\0'+job['text']).encode()).hexdigest()
        paths[job['id']]=cached=cache/(key+'.wav')
        if cached.exists():
            shutil.copyfile(cached,out/('%04d.wav'%job['id']))
        else:missing.append(job)
    if missing:
        channels.generate(k,missing,out,log)
        for j in missing:
            tmp=cache/(uid()+'.part')
            shutil.copyfile(out/('%04d.wav'%j['id']),tmp)
            tmp.replace(paths[j['id']])
    log(f'Đang căn thời gian · {len(jobs)-len(missing)} câu từ bộ nhớ đệm')
    result=[]
    for j,c in zip(jobs,targets):
        p=out/("%04d.wav"%j['id'])
        a=E.trim(E.pcm(p.read_bytes()))
        if not a:raise ValueError('Giọng trống')
        a,_=E.fit(a,c['b']-c['a'])
        with wave.open(str(p),'wb') as w:
            w.setparams((1,2,E.RATE,0,'NONE',''));w.writeframes(a.tobytes())
        result.append(clip('A1',c['a'],c['a']+round(len(a)/E.N),j['text'],file=str(p.resolve()),pair=c['pair'],role=c['role']))
    return result

def find_tesseract_exe():
    exe=shutil.which('tesseract')
    if exe:return exe
    base_dir=Path(__file__).resolve().parent
    local_prog=Path(os.environ.get('LOCALAPPDATA') or Path.home())/'Programs'/'Tesseract-OCR'/'tesseract.exe'
    for cand in (
        base_dir/'bin'/'tesseract'/'tesseract.exe',
        base_dir.parent/'bin'/'tesseract'/'tesseract.exe',
        local_prog,
        Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe'),
        Path(r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe'),
    ):
        if cand.is_file():return str(cand)
    return ''

def ocr(m,lang,cancel,log):
    if not re.fullmatch('[A-Za-z_+0-9]+',lang):raise ValueError('Mã ngôn ngữ Tesseract không hợp lệ')
    tess_exe=find_tesseract_exe()
    if not tess_exe:raise ValueError('Cài Tesseract và gói ngôn ngữ trước khi dùng OCR')
    result=[]
    with tempfile.TemporaryDirectory() as d:
        L.run(base()+['-i',m['file'],'-vf','fps=3,crop=iw:ih*0.36:0:ih*0.64,scale=960:-2','%07d.png'],d)
        for i,p in enumerate(sorted(Path(d).glob('*.png'))):
            if cancel.is_set():break
            if i%10==0:log('OCR • '+E.stamp(round(i*1000/3)))
            text=L.run([tess_exe,str(p),'stdout','-l',lang,'--psm','6'],timeout=15).decode('utf8').strip()
            if not text:continue
            a=round(i*1000/3);b=min(round((i+1)*1000/3),m['dur'])
            if result and result[-1]['source']==text and result[-1]['end']==a:result[-1]['end']=b
            elif b>a:result.append(dict(source=text,start=a,end=b))
    return result

def join(files,dest):
    meta=[probe(x) for x in files]
    w,h=[meta[0][key]//2*2 for key in ('w','h')]
    args=base();filters=[];labels=''
    for i,x in enumerate(meta):
        args+=['-i',x['file']]
        filters.append(f"[{i}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p,setpts=PTS-STARTPTS[v{i}]")
        sound=f"[{i}:a:0]aresample=44100,aformat=channel_layouts=stereo,apad" if x['audio'] else "anullsrc=r=44100:cl=stereo"
        filters.append(f"{sound},atrim=duration={x['dur']/1000},asetpts=PTS-STARTPTS[a{i}]")
        labels+=f'[v{i}][a{i}]'
    filters.append(labels+f'concat=n={len(files)}:v=1:a=1[v][a]')
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d,'joined.mp4')
        L.run(args+['-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-c:v','libx264','-preset','veryfast','-c:a','aac',str(tmp)])
        with open(dest,'xb') as out,tmp.open('rb') as src:shutil.copyfileobj(src,out)
    return 'Ghép xong'
