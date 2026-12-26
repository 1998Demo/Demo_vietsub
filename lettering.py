"""Shared text layout for preview frames and exported video."""
from pathlib import Path
import subprocess, tempfile, json, re, os

EFFECTS=['Tĩnh','Mờ dần','Phóng to','Trượt lên','Trượt ngang','Phát sáng']
LABELS={'title':'T1 · Text','source':'S1 · Chữ gốc','subtitle':'S2 · Bản dịch'}

def default(key):
    return dict(anchor=5,alpha=100,spacing=0,enabled=False,font='Arial',size=54 if key=='title' else 40,
                color='#FFFFFF',edge='#101018',outline=2,shadow=1,bold=True,
                italic=False,underline=False,effect=EFFECTS[0],x=50,
                y={'title':18,'source':72,'subtitle':86}[key],
                bg_enabled=False,bg_color='#000000',bg_alpha=55,angle=0,scale_x=100,scale_y=100)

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
        align=number(s['anchor'],4,6);spacing=number(s['spacing'],0,20)
        alpha=round(255*(100-number(s['alpha'],0,100))/100)
        bstyle=3 if s.get('bg_enabled') else 1
        bg_hex=s.get('bg_color','#000000') if re.fullmatch('#[0-9A-Fa-f]{6}',str(s.get('bg_color',''))) else '#000000'
        bg_a=round(255*(100-number(s.get('bg_alpha',55),0,100))/100)
        back_col=f'&H{bg_a:02X}'+bg_hex[5:7]+bg_hex[3:5]+bg_hex[1:3]
        sx=number(s.get('scale_x',100),25,300);sy=number(s.get('scale_y',100),25,300)
        ang=number(s.get('angle',0),-180,180)
        head+=f"Style: {key},{font},{size},{color(s['color'])},&H00FFFFFF,{color(s['edge'])},{back_col},{flags},0,{sx},{sy},{spacing},{ang},{bstyle},{border},{shadow},{align},12,12,0,1\n"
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
            if alpha:pos+=rf'\alpha&H{alpha:02X}&'
            cs=a//10
            events.append(f"Dialogue: {int(key=='title')},{stamp(cs)},{stamp(max(cs+1,b//10))},{key},,0,0,0,,{{{pos}}}{content(text)}")
    return head+'\n'.join(events)+'\n'
FONTDIR=Path(__file__).resolve().parent/'fonts'
ASSETS_FONTDIR=Path(__file__).resolve().parent/'assets'/'fonts'
USER_FONTDIR=Path.home()/'.dm_editor'/'fonts'
def font_filter(d):
    import shutil
    fonts=[]
    for folder in (ASSETS_FONTDIR,FONTDIR,USER_FONTDIR):
        if folder.is_dir():
            fonts.extend(p for p in folder.glob('*') if p.suffix.lower() in ('.ttf','.otf') and p.is_file())
    if not fonts:return 'ass=text.ass'
    local=Path(d,'fonts')
    local.mkdir(exist_ok=True)
    for p in fonts:
        dst=local/p.name
        if dst.exists():continue
        try:os.link(p,dst)
        except OSError:shutil.copyfile(p,dst)
    return 'ass=text.ass:fontsdir=fonts'

def from_translated_srt(project):
    """S1 preserves the supplied file, S2 and voice are editable independently."""
    for r in project['rows']:
        r.update(subtitle=r['source'],dub=' '.join(r['source'].split()),manual=True)
    styles=project.setdefault('styles',{})
    styles.setdefault('source',{})['enabled']=False
    styles.setdefault('subtitle',{})['enabled']=True
