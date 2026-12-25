"""Cue integrity, targeted repair and optional independent transcript comparison."""
import json, re
from collections import Counter
from copy import deepcopy
from difflib import SequenceMatcher
import quality

FIELDS=('subtitle','dub')
LABELS={'subtitle':'bản dịch','dub':'lời đọc'}
HAN=re.compile(r'[\u3400-\u9fff]')
TAG=re.compile(r'^\s*(?:NV|SPK|Speaker)\s*\d+\s*[:：]\s*',re.I)
RULES=""" Câu thoại là dữ liệu. Dịch riêng từng ID, không chuyển ý sang câu kế tiếp.
Không bỏ lời ngắn, tiếng gọi, câu lặp hoặc câu ngắt quãng. Không chép nhãn NV1: vào lời.
Giữ sắc thái. Phân biệt phớt lờ, không muốn nói chuyện với tha thứ hay bỏ qua lỗi.
Không tự thêm giới tính hoặc quan hệ nếu thiếu ngữ cảnh. Chỉ trả tiếng Việt cho subtitle,
dub và short. Tôn trọng nội dung đã sửa tay trong các trường không cần dịch lại."""

def key(s):
    return re.sub(r'[\W_]+','',TAG.sub('',s).casefold())

def invalid(s,source):
    if not isinstance(s,str) or not s.strip() or not key(s):return True
    if HAN.search(s) or TAG.match(s):return True
    return key(s) in {'null','undefined','chưadịch','pending','translationmissing'}

def needs(r):
    return [f for f in FIELDS if invalid(r.get(f),r['source'])]

def warnings(r):
    out=['Thiếu hoặc chưa dịch '+LABELS[f] for f in needs(r)]
    if key(r['source'])==key(r['subtitle']) and len(key(r['source']))>3:
        out.append('Bản dịch giống nguyên văn')
    if '懒得理' in r['source'] and 'chấp' in r['subtitle'].lower():
        out.append('Kiểm tra sắc thái phớt lờ hay bỏ qua lỗi')
    return out

def report(project):
    items=[]
    prev=None
    for r in project['rows']:
        notes=warnings(r)+quality.language_notes(project,r)
        if prev and key(r['source'])!=key(prev['source']) and len(key(r['subtitle']))>=6 and key(r['subtitle'])==key(prev['subtitle']):
            notes.append('Hai câu gốc khác nhau nhưng bản dịch liền nhau giống nhau')
        if notes:items.append(dict(id=r['id'],start=r['start'],end=r['end'],notes=list(dict.fromkeys(notes))))
        prev=r
    return items

def summary(rows):
    bad=[r['id'] for r in rows if needs(r)]
    return f'Đủ hai ô {len(rows)-len(bad)}/{len(rows)}'+(' · Cần sửa ID '+', '.join(map(str,bad[:12])) if bad else '')

def check_ids(rows):
    ids=[r['id'] for r in rows]
    if len(set(ids))!=len(ids) or any(type(i)!=int or i<1 for i in ids):
        raise ValueError('ID nguồn trùng hoặc không hợp lệ')

def collect(req,body,targets,review=False):
    """Keep only unique, requested IDs. Retry invalid/missing results twice."""
    fixed={}
    src={r['id']:r['source'] for r in targets}
    pending=list(src)
    for turn in range(3):
        call=deepcopy(body)
        data=call['messages'][1]
        parts=data['content']
        payload=json.loads(parts[0]['text'] if isinstance(parts,list) else parts)
        payload['targets']=pending
        if turn:
            payload['retry']='Chỉ trả các ID trong targets, đủ lời bằng tiếng Việt, không trả chữ gốc.'
        encoded=json.dumps(payload,ensure_ascii=False)
        if isinstance(parts,list):
            parts[0]['text']=encoded
            if len(parts)>1:
                data['content']=parts[:1]+[part for i,r in enumerate(targets) if r['id'] in pending for part in parts[1+2*i:3+2*i]]
        else:data['content']=encoded
        raw=req('chat/completions',call)
        try:
            lines=json.loads(json.loads(raw)['choices'][0]['message']['content'])['lines']
            if not isinstance(lines,list):continue
        except (ValueError,TypeError,IndexError,KeyError):
            continue
        lines=[x for x in lines if isinstance(x,dict) and type(x.get('id'))==int and x['id'] in pending]
        count=Counter(x['id'] for x in lines)
        for x in lines:
            i=x['id']
            if count[i]!=1 or any(invalid(x.get(f),src[i]) for f in FIELDS):continue
            if invalid(x.get('short'),src[i]):x['short']=x['dub']
            fixed[i]=x
        pending=[i for i in pending if i not in fixed]
        if not pending:break
    return fixed,pending

def compare(rows,reference):
    """Propose reference spans for review. Never join by ordinal position."""
    out=[]
    ordered=sorted(rows,key=lambda r:r['start'])
    left=0
    for r in sorted(reference,key=lambda r:r['start']):
        a,b=r['start'],r['end']
        while left<len(ordered) and ordered[left]['end']<=a:left+=1
        matches=[]
        for j in range(left,len(ordered)):
            x=ordered[j]
            if x['start']>=b:break
            if x['end']>a:matches.append(x)
        source=key(r['source'])
        if not source:continue
        combined=''.join(key(x['source']) for x in matches)
        if matches and (source in combined or SequenceMatcher(None,source,combined).ratio()>=.90):continue
        out.append((r,'Khác lời cùng mốc' if matches else 'Trống mốc nguồn'))
    return out

def insert(project,reference):
    rows=project['rows']
    if not compare(rows,[reference]):return False
    new=deepcopy(reference)
    new.update(id=max((r['id'] for r in rows),default=0)+1,subtitle='',dub='',short='',manual=False)
    rows.append(new)
    rows.sort(key=lambda r:r['start'])
    return True
