"""Cue integrity, targeted repair and optional independent transcript comparison."""
import json, re
from collections import Counter
from copy import deepcopy
from difflib import SequenceMatcher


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

