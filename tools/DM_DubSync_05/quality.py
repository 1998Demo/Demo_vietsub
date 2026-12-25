"""Conservative, explainable flags. These tests cannot establish semantic equivalence."""
import re
from collections import Counter
import unicodedata

def norm(s):
    return ' '.join(unicodedata.normalize('NFC',s).casefold().split())

def digits(s):
    return Counter(re.findall(r'\d+(?:[.,:/]\d+)*%?',s))

def tokens(s, words):
    return set(re.findall(r'\b(?:'+words+r')\b',norm(s)))

def check(project,row,text,reference=''):
    issues=[]
    source=row['source']
    if not text.strip():return ['Thiếu nội dung']
    if re.search(r'[\u3400-\u9fff]',text):issues.append('Còn chữ Hán')
    if digits(source) and digits(source)!=digits(text):issues.append('Đối chiếu số gốc')
    for original,expected in project.get('glossary',{}).items():
        if norm(original) in norm(source) and norm(expected) not in norm(text):
            issues.append('Thiếu thuật ngữ '+expected)
    if reference:
        if digits(reference)!=digits(text):issues.append('Khác số với bản dịch')
        for words,label in [
                ('không|chưa|chẳng|đừng|chớ|chả','phủ định'),
                ('anh|chị|em|tôi|con|mẹ|ba|bố|tao|mày|ngươi|ta|cậu|tớ|cô|chú|ông|bà','xưng hô'),
                ('triệu|tỷ|tỉ|nghìn|ngàn|trăm|vạn|đồng|phút|giờ|ngày|tháng|năm','đơn vị')]:
            if tokens(reference,words)!=tokens(text,words):
                issues.append('Khác '+label)
    return issues

def audit_line(project,row,text):
    return list(dict.fromkeys(check(project,row,row['subtitle'])+check(project,row,text,row['subtitle'])))

def safe_change(project,row,old,new):
    return bool(new and new.strip()) and not check(project,row,new,old) and not check(project,row,new,row['subtitle'])

def language_notes(project,row):
    notes=audit_line(project,row,row['dub'])
    if re.search('不要|不能|没有|不许|千万别|不是|不可以|别去',row['source']):
        for k in ['subtitle','dub']:
            if not tokens(row[k],'không|chưa|chẳng|đừng|chớ|chả|cấm|đâu|khỏi|đừng có'):
                notes.append('Kiểm tra ý phủ định trong '+('bản dịch' if k=='subtitle' else 'lời đọc'))
    return list(dict.fromkeys(notes))
