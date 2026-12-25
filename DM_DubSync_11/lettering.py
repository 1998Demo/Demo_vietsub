"""Shared text layout for preview frames and exported video."""
from pathlib import Path
import subprocess, tempfile, json, re, os

EFFECTS=['Tĩnh','Mờ dần','Phóng to','Trượt lên','Trượt ngang','Phát sáng']
LABELS={'title':'T1 · Text','source':'S1 · Chữ gốc','subtitle':'S2 · Bản dịch'}

def default(key):
    return dict(enabled=False,font='Arial',size=54 if key=='title' else 40,
                color='#FFFFFF',edge='#101018',outline=2,shadow=1,bold=True,
                italic=False,underline=False,effect=EFFECTS[0],x=50,
                y={'title':18,'source':72,'subtitle':86}[key])

def resolve(project,key):
    return {**default(key),**project.get('styles',{}).get(key,{})}

def enabled(p):
    return any(resolve(p,key)['enabled'] for key in LABELS)

def run(args,cwd=None,timeout=None):
    proc=subprocess.run(args,cwd=cwd,capture_output=True,timeout=timeout,
                        creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    if proc.returncode:
        raise ValueError(proc.stderr.decode(errors='replace')[-600:])
    return proc.stdout

def dimensions(video):
    if not video:return 1280,720
    data=json.loads(run(['ffprobe','-v','error','-select_streams','v:0','-show_entries',
                         'stream=width,height:stream_side_data=rotation','-of','json',str(Path(video).resolve())],timeout=10))
    stream=data['streams'][0]
    w,h=stream['width'],stream['height']
    if any(abs(i.get('rotation',0))%180==90 for i in stream.get('side_data_list',[])):return h,w
    return w,h

def color(s):
    if not re.fullmatch('#[0-9A-Fa-f]{6}',s):raise ValueError('Mã màu phải là #RRGGBB')
    return '&H00'+s[5:7]+s[3:5]+s[1:3]

def number(s,a,b):
    i=int(s)
    if not a<=i<=b:raise ValueError(f'Giá trị {i} ngoài khoảng {a}–{b}')
    return i

def stamp(cs):
    return f'{cs//360000}:{cs//6000%60:02}:{cs//100%60:02}.{cs%100:02}'

def content(text):
    return text.replace('\\','＼').replace('{','｛').replace('}','｝').replace('\r','').replace('\n',r'\N')

def script(project,shape):
    w,h=shape
    scale=720/min(w,h)
    W,H=round(w*scale),round(h*scale)
    head=f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
ScaledBorderAndShadow: yes
WrapStyle: 0
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
"""
    events=['[Events]','Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text']
    for key in LABELS:
        s=resolve(project,key)
        if not s['enabled']:continue
        font=s['font'].strip()
        if not font or re.search(r'[,\r\n]',font):raise ValueError('Tên phông không hợp lệ')
        size=number(s['size'],8,240)
        flags=','.join('-1' if s[k] else '0' for k in ('bold','italic','underline'))
        fx=s['effect']
        if fx not in EFFECTS:raise ValueError('Hiệu ứng không hợp lệ')
        border=number(s['outline'],0,20)
        shadow=number(s['shadow'],0,20)
        head+=f"Style: {key},{font},{size},{color(s['color'])},&H00FFFFFF,{color(s['edge'])},&H80000000,{flags},0,100,100,0,0,1,{border},{shadow},5,12,12,0,1\n"
        x=round(W*number(s['x'],0,100)/100)
        y=round(H*number(s['y'],0,100)/100)
        if key=='title':
            items=[project.get('title',{})]
        else:items=project.get('rows',[])
        for r in items:
            text=r.get(key,'').strip()
            if not text:continue
            a,b=r['start'],r['end']
            if not 0<=a<b:raise ValueError('Kiểm tra thời gian hiển thị chữ')
            t=min(360,max(1,(b-a)//3))
            pos=rf'\pos({x},{y})'
            if fx=='Mờ dần':pos+=rf'\fad({t},{t})'
            elif fx=='Phóng to':pos+=rf'\fscx55\fscy55\t(0,{t},\fscx100\fscy100)'
            elif fx=='Trượt lên':pos=rf'\move({x},{y+80},{x},{y},0,{t})'
            elif fx=='Trượt ngang':pos=rf'\move({x-160},{y},{x},{y},0,{t})'
            elif fx=='Phát sáng':pos+=r'\blur5\bord6'
            cs=a//10
            events.append(f"Dialogue: {int(key=='title')},{stamp(cs)},{stamp(max(cs+1,b//10))},{key},,0,0,0,,{{{pos}}}{content(text)}")
    return head+'\n'.join(events)+'\n'

def preview(project,video,ms,size=(512,310)):
    shape=dimensions(video)
    with tempfile.TemporaryDirectory() as d:
        Path(d,'text.ass').write_text(script(project,shape),encoding='utf-8')
        inputs=(['-ss',f'{ms/1000:.3f}','-i',str(Path(video).resolve())] if video else
                ['-f','lavfi','-i','color=c=0x232335:s=1280x720'])
        vf=f'setpts=PTS-STARTPTS+{ms}/1000/TB,{font_filter(d)},scale={int(size[0])}:{int(size[1])}:force_original_aspect_ratio=decrease'
        data=run(['ffmpeg','-nostdin','-v','error',*inputs,'-vf',vf,'-frames:v','1','-f','image2pipe','-vcodec','png','pipe:1'],d,20)
        if not data:raise ValueError('Không có hình ở mốc này. Hãy chọn thời gian sớm hơn.')
        return data

def export(project,video,dest,audio=None):
    video=Path(video).resolve()
    dest=Path(dest).resolve()
    if dest.exists():raise FileExistsError('Hãy dùng tên video mới.')
    if not enabled(project):raise ValueError('Hãy bật ít nhất một lớp chữ.')
    doc=script(project,dimensions(video))
    if 'Dialogue: ' not in doc:raise ValueError('Chưa nhập nội dung cho lớp đang bật.')
    with tempfile.TemporaryDirectory() as d:
        Path(d,'text.ass').write_text(doc,encoding='utf-8')
        inp=['-i',str(video)]
        if audio:inp+=['-i',str(Path(audio).resolve())]
        run(['ffmpeg','-nostdin','-n','-v','error',*inp,'-map','0:v:0','-map','1:a:0' if audio else '0:a:0?',
             '-vf',font_filter(d)+',pad=ceil(iw/2)*2:ceil(ih/2)*2','-c:v','libx264','-pix_fmt','yuv420p','-crf','18',
             '-preset','veryfast','-c:a','aac','-movflags','+faststart',str(dest)],d)
    return dest

FONTDIR=Path(__file__).resolve().parent/'fonts'

def add_font(filename):
    import hashlib
    try:from fontTools.ttLib import TTFont
    except ImportError:raise ValueError('Cài fontTools bằng Cai_Font.cmd rồi mở lại DM Tool.') from None
    path=Path(filename)
    ext=path.suffix.lower()
    if ext not in ('.ttf','.otf'):raise ValueError('Chọn tệp TTF hoặc OTF.')
    with TTFont(path) as f:
        name=f['name'].getBestFamilyName()
        if not name or re.search(r'[,\r\n]',name):raise ValueError('Tên phông không hợp lệ.')
        missing=[c for c in 'ĂÂĐÊÔƠƯăâđêôơưếệởự' if ord(c) not in f.getBestCmap()]
        if missing:raise ValueError('Phông thiếu ký tự tiếng Việt: '+''.join(missing))
    data=path.read_bytes()
    FONTDIR.mkdir(exist_ok=True)
    (FONTDIR/(hashlib.sha256(data).hexdigest()+ext)).write_bytes(data)
    return name

def font_filter(d):
    import shutil
    fonts=[p for p in FONTDIR.glob('*') if p.suffix.lower() in ('.ttf','.otf') and p.is_file()]
    if not fonts:return 'ass=text.ass'
    local=Path(d,'fonts')
    local.mkdir()
    for p in fonts:
        try:os.link(p,local/p.name)
        except OSError:shutil.copyfile(p,local/p.name)
    return 'ass=text.ass:fontsdir=fonts'

def from_translated_srt(project):
    """S1 preserves the supplied file, S2 and voice are editable independently."""
    for r in project['rows']:
        r.update(subtitle=r['source'],dub=' '.join(r['source'].split()),manual=True)
    styles=project.setdefault('styles',{})
    styles.setdefault('source',{})['enabled']=False
    styles.setdefault('subtitle',{})['enabled']=True
