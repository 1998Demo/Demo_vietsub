"""Shared text layout for preview frames and exported video."""
from pathlib import Path
import subprocess, tempfile, json, re, os

EFFECTS=[
    'Tĩnh','Mờ dần','Phóng to','Trượt lên','Trượt ngang','Phát sáng',
    'Pop In','Trượt xuống','Bounce In','Typewriter',
    'Karaoke','Highlight','Pulse','Wave','Shake','Gradient',
    'Fade Out','Zoom Out','Slide Out','Blur Out',
]
EFFECT_GROUPS={
    'Xuất hiện':['Tĩnh','Mờ dần','Pop In','Phóng to','Trượt lên','Trượt xuống','Trượt ngang','Bounce In','Typewriter'],
    'Hiển thị':['Phát sáng','Karaoke','Highlight','Pulse','Gradient','Shake','Wave'],
    'Biến mất':['Fade Out','Zoom Out','Slide Out','Blur Out'],
}
LABELS={'title':'T1 · Text','source':'S1 · Chữ gốc','subtitle':'S2 · Bản dịch'}

def default(key):
    return dict(anchor=5,alpha=100,spacing=0,enabled=False,
                font='Be Vietnam Pro',weight='Black',size=64 if key=='title' else 56,
                color='#FFFFFF',edge='#000000',
                outline=4,outline_enabled=True,outline_alpha=100,outline_join='round',
                shadow=2,shadow_enabled=True,shadow_color='#000000',shadow_alpha=60,shadow_blur=4,shadow_dist=3,shadow_angle=90,
                bold=True,italic=False,underline=False,strikeout=False,effect=EFFECTS[0],
                x=50,y={'title':18,'source':72,'subtitle':82}[key],
                bg_enabled=False,bg_color='#000000',bg_alpha=60,bg_radius=6,bg_pad_x=12,bg_pad_y=6,bg_mode='block',
                angle=0,scale_x=100,scale_y=100,
                box_w=90,max_rows=2 if key=='subtitle' else 0,wrap_mode='balanced',line_spacing=1.15,
                v_anchor='bottom' if key=='subtitle' else 'middle',
                keep_ratio=True,scale_stroke=True,scale_shadow=True)


def wrap_text_for_box(text, max_rows=0, wrap_mode='balanced', box_w=84, font_size=40, shape=(1080, 1920)):
    """Wrap subtitle text cleanly by word boundaries without dropping words or splitting Vietnamese diacritics.
    Returns (wrapped_text, actual_rows, warning_msg)."""
    raw = str(text or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not raw:
        return '', 0, ''
    w, h = shape if shape and min(shape) > 0 else (1080, 1920)
    W = int(round(w))
    avail_px = max(120.0, W * max(15, min(100, float(box_w or 84))) / 100.0)
    char_px = max(8.0, float(font_size or 48) * 0.52)
    chars_per_line = max(4, int(avail_px / char_px))

    mr = int(max_rows or 0)
    # Preserve manual newlines when max_rows == 0 (Auto)
    if mr <= 0:
        out_lines = []
        for para in raw.split('\n'):
            words = para.split()
            if not words:
                continue
            cur = words[0]
            for wd in words[1:]:
                if len(cur) + 1 + len(wd) <= chars_per_line:
                    cur += ' ' + wd
                else:
                    out_lines.append(cur)
                    cur = wd
            out_lines.append(cur)
        res = '\n'.join(out_lines) if out_lines else raw
        return res, max(1, len(out_lines)), ''

    words = raw.split()
    if not words:
        return '', 0, ''

    if mr == 1:
        line = ' '.join(words)
        warn = ''
        if len(line) > int(chars_per_line * 1.15):
            warn = f'Văn bản dài ({len(line)} ký tự) vượt chiều rộng khung — nên tăng chiều rộng, giảm cỡ chữ hoặc tăng lên 2 dòng.'
        return line, 1, warn

    if wrap_mode == 'balanced':
        # Partition words into up to `mr` visually balanced lines without breaking any word
        n_rows = min(mr, len(words))
        total_len = sum(len(x) for x in words) + max(0, len(words) - 1)
        target = total_len / n_rows
        lines = []
        idx = 0
        for r in range(n_rows):
            if r == n_rows - 1:
                lines.append(' '.join(words[idx:]))
                break
            cur = [words[idx]]
            idx += 1
            cur_len = len(cur[0])
            while idx < len(words) - (n_rows - 1 - r):
                nxt_len = cur_len + 1 + len(words[idx])
                if abs(nxt_len - target) <= abs(cur_len - target):
                    cur.append(words[idx])
                    cur_len = nxt_len
                    idx += 1
                else:
                    break
            lines.append(' '.join(cur))
        longest = max((len(ln) for ln in lines), default=0)
        warn = ''
        if longest > int(chars_per_line * 1.18):
            warn = f'Khung hơi hẹp cho {n_rows} dòng — nên tăng chiều rộng khung, giảm cỡ chữ hoặc tăng số dòng.'
        return '\n'.join(lines), len(lines), warn

    # Mode 'max_rows': greedy width wrap, never drops words; warns if lines > mr
    lines = []
    cur = words[0]
    for wd in words[1:]:
        if len(cur) + 1 + len(wd) <= chars_per_line:
            cur += ' ' + wd
        else:
            lines.append(cur)
            cur = wd
    lines.append(cur)
    warn = ''
    if len(lines) > mr:
        warn = f'Nội dung cần {len(lines)} dòng (vượt giới hạn {mr} dòng) — không cắt chữ; hãy tăng chiều rộng, giảm cỡ chữ hoặc tăng số dòng.'
    return '\n'.join(lines), len(lines), warn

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
    w,h=shape if shape and min(shape)>0 else (1080,1920)
    W,H=int(round(w)),int(round(h))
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
        size=number(s['size'],8,300)
        is_bold=bool(s.get('bold')) or str(s.get('weight','')).lower() in ('semibold','bold','extrabold','black')
        is_italic=bool(s.get('italic')) or str(s.get('weight','')).lower()=='italic'
        try:
            import subtitle_renderer as _SR
            ass_size=round(size*_SR.get_ass_fontsize_multiplier(font,s.get('weight','Black'),is_bold,is_italic))
        except Exception:
            ass_size=round(size*1.27)
        flags=','.join('-1' if v else '0' for v in (is_bold,is_italic,bool(s.get('underline')),bool(s.get('strikeout'))))
        fx=s.get('effect',EFFECTS[0])
        if fx not in EFFECTS:fx=EFFECTS[0]
        border=number(s['outline'],0,20) if s.get('outline_enabled',True) else 0
        shadow=number(s['shadow'],0,20) if s.get('shadow_enabled',True) else 0
        h_align=number(s['anchor'],4,6)
        v_anc=s.get('v_anchor','middle')
        if v_anc=='bottom':align={4:1,5:2,6:3}[h_align]
        elif v_anc=='top':align={4:7,5:8,6:9}[h_align]
        else:align=h_align
        spacing=number(s['spacing'],0,20)
        alpha=round(255*(100-number(s['alpha'],0,100))/100)
        bstyle=3 if s.get('bg_enabled') else 1
        bg_hex=s.get('bg_color','#000000') if re.fullmatch('#[0-9A-Fa-f]{6}',str(s.get('bg_color',''))) else '#000000'
        bg_a=round(255*(100-number(s.get('bg_alpha',55),0,100))/100)
        back_col=f'&H{bg_a:02X}'+bg_hex[5:7]+bg_hex[3:5]+bg_hex[1:3]
        sx=number(s.get('scale_x',100),25,300);sy=number(s.get('scale_y',100),25,300)
        ang=number(s.get('angle',0),-180,180)
        box_w=max(15,min(100,int(s.get('box_w',84))))
        margin_h=max(12,round(W*(100-box_w)/200))
        head+=f"Style: {key},{font},{ass_size},{color(s['color'])},&H00FFFFFF,{color(s['edge'])},{back_col},{flags},{sx},{sy},{spacing},{ang},{bstyle},{border},{shadow},{align},{margin_h},{margin_h},0,1\n"
        x=round(W*number(s['x'],0,100)/100)
        y=round(H*number(s['y'],0,100)/100)
        if key=='title':
            items=[project.get('title',{})]
        else:items=project.get('rows',[])
        for r in items:
            raw_text=r.get(key,'').strip()
            if not raw_text:continue
            text,_nrows,_warn=wrap_text_for_box(
                raw_text,max_rows=s.get('max_rows',0),wrap_mode=s.get('wrap_mode','balanced'),
                box_w=box_w,font_size=size,shape=shape,
            )
            a,b=r['start'],r['end']
            if not 0<=a<b:raise ValueError('Kiểm tra thời gian hiển thị chữ')
            dur_ms=max(10,b-a)
            t=min(360,max(1,dur_ms//3))
            pos=rf'\pos({x},{y})'
            if fx=='Mờ dần':pos+=rf'\fad({t},{t})'
            elif fx=='Phóng to':pos+=rf'\fscx55\fscy55\t(0,{t},\fscx100\fscy100)'
            elif fx=='Pop In':pos+=rf'\fscx40\fscy40\t(0,{max(60,t//2)},\fscx112\fscy112)\t({max(60,t//2)},{t},\fscx100\fscy100)'
            elif fx=='Bounce In':pos+=rf'\fscx60\fscy60\t(0,{t//2},\fscx115\fscy92)\t({t//2},{t},\fscx100\fscy100)'
            elif fx=='Trượt lên':pos=rf'\move({x},{y+80},{x},{y},0,{t})'
            elif fx=='Trượt xuống':pos=rf'\move({x},{y-80},{x},{y},0,{t})'
            elif fx=='Trượt ngang':pos=rf'\move({x-160},{y},{x},{y},0,{t})'
            elif fx=='Phát sáng':pos+=r'\blur5\bord6'
            elif fx=='Pulse':pos+=rf'\t(0,{dur_ms//2},\fscx106\fscy106)\t({dur_ms//2},{dur_ms},\fscx100\fscy100)'
            elif fx=='Shake':pos+=rf'\t(0,120,\frz2)\t(120,240,\frz-2)\t(240,360,\frz0)'
            elif fx=='Wave':pos+=rf'\t(0,{dur_ms//2},\frz1.5)\t({dur_ms//2},{dur_ms},\frz-1.5)'
            elif fx=='Gradient':pos+=r'\blur2\3c&HFF6600&'
            elif fx=='Fade Out':pos+=rf'\fad(0,{t})'
            elif fx=='Zoom Out':pos+=rf'\t({max(0,dur_ms-t)},{dur_ms},\fscx55\fscy55\alpha&HFF&)'
            elif fx=='Slide Out':pos=rf'\move({x},{y},{x},{y+70},{max(0,dur_ms-t)},{dur_ms})'
            elif fx=='Blur Out':pos+=rf'\t({max(0,dur_ms-t)},{dur_ms},\blur12\alpha&HFF&)'
            if alpha:pos+=rf'\alpha&H{alpha:02X}&'
            cs=a//10
            body_txt=content(text)
            if fx in ('Karaoke','Highlight','Typewriter'):
                words=body_txt.split(' ')
                if len(words)>1:
                    k_cs=max(5,int((dur_ms/10)/len(words)))
                    tag='\\kf' if fx=='Karaoke' else '\\k'
                    body_txt=' '.join(f'{{{tag}{k_cs}}}{w_i}' for w_i in words)
            events.append(f"Dialogue: {int(key=='title')},{stamp(cs)},{stamp(max(cs+1,b//10))},{key},,0,0,0,,{{{pos}}}{body_txt}")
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
