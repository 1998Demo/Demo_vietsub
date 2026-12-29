"""TunVN • Advanced Voice Studio (Lồng tiếng phụ đề thủ công).
- Default scope ALWAYS 'Toàn bộ phụ đề' (8 scopes, direct from Timeline model)
- Real TTS Providers: Microsoft Edge Neural TTS (vi-VN), Google Gemini 3.8 TTS, OpenAI TTS, Piper Local ONNX
- 2 Brand Character Profiles: DM_MALE_01 (Minh Khôi – Thanh niên thanh tú) & DM_FEMALE_01 (An Nhiên – Cô gái hoạt ngôn)
- Consistent Dual-Voice Male/Female speaker assignment (never alternates blindly on even/odd lines)
- 20 Movie Genres + 21 Emotions (0-100%) + 5-column horizontal controls (Luồng | Tốc độ | Cao độ | Vol gốc | Vol lồng)
- SHA-256 Smart Audio Cache + Checkpoint Resume + Adaptive Concurrency + Post-Synthesis QA + Retry Failed
- Direct Timeline (A1 merged or A1/A2/A3 split) & Player commit with 100% ThemeManager sync."""
import asyncio
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import messagebox as mb, ttk
import unicodedata
import wave

import ai_runtime_core as AIR

def _strip_accents(s: str) -> str:
    """Normalize Vietnamese text for accent-insensitive search (e.g. 'nu' -> 'nữ', 'hai dang' -> 'hải đăng')."""
    s = (s or '').replace('đ', 'd').replace('Đ', 'D')
    return ''.join(ch for ch in unicodedata.normalize('NFD', s) if unicodedata.category(ch) != 'Mn').lower()

try:
    import winsound
except Exception:
    winsound = None

import importlib.util as _imp_util
_EDGE_TTS_SPEC = _imp_util.find_spec('edge_tts')
edge_tts = None  # Lazily imported only when Microsoft Edge Neural TTS is actually invoked!


def _ensure_edge_tts():
    global edge_tts
    if edge_tts is None and _EDGE_TTS_SPEC is not None:
        import edge_tts as _et
        edge_tts = _et
    return edge_tts


_requests = None


def _ensure_requests():
    global _requests
    if _requests is None:
        try:
            import requests as _rq
            _requests = _rq
        except Exception:
            _requests = None
    return _requests

import branding_manager as BM
import bgm_stem_manager as BSM
import channels
import local_tts_hub as LTH
import studio_core as C
from studio_core import E, TEXT, clip, subtitles
import tts_diagnostics as TD
import vn_tts_normalizer as VTN

DM_DIR = Path.home() / '.dm_editor'
TTS_CACHE_DIR = DM_DIR / 'tts_cache'
TTS_PREFS_PATH = DM_DIR / 'voice_studio_prefs.json'
TTS_CHECKPOINT_PATH = DM_DIR / 'tts_checkpoint.json'
TTS_OUT_ROOT = Path.home() / 'DMStudioAudio'

# ── SCOPES (§02 — DEFAULT ALWAYS 'Toàn bộ phụ đề') ───────────────────────────
TTS_SCOPES = (
    'Toàn bộ phụ đề',
    'Những dòng đang chọn',
    'Từ dòng ... đến dòng ...',
    'Theo khoảng thời gian',
    'Chỉ nhân vật đang chọn',
    'Những câu chưa có giọng',
    'Những câu đã chỉnh sửa',
    'Chỉ chạy lại câu lỗi',
)

# ── 20 MOVIE GENRES (§08) ────────────────────────────────────────────────────
MOVIE_GENRES = (
    'Tự động phân tích', 'Tự nhiên đời thường', 'Ngôn tình', 'Tổng tài',
    'Cổ trang', 'Kiếm hiệp', 'Tiên hiệp', 'Huyền huyễn', 'Xuyên không',
    'Hài hước', 'Hành động', 'Tâm lý tình cảm', 'Gia đình', 'Trinh thám',
    'Kinh dị', 'Hoạt hình', 'Review phim', 'Thuyết minh', 'Kể chuyện', 'Tùy chỉnh',
)

GENRE_ACTING_HINTS = {
    'Tổng tài': 'Nam trầm vừa, lạnh lùng, dứt khoát; nữ thanh lịch, độc lập, sắc sảo.',
    'Ngôn tình': 'Nam mềm mại, dịu dàng, ấm áp; nữ ngọt ngào, tự nhiên, tình cảm.',
    'Cổ trang': 'Nam đĩnh đạc, uy nghiêm; nữ nền nã, thanh thoát.',
    'Hài hước': 'Nam dí dỏm, tỉnh bơ; nữ hoạt ngôn, tinh nghịch.',
    'Hành động': 'Nam mạnh mẽ, quyết đoán; nữ dứt khoát, tập trung.',
    'Review phim': 'Giọng kể rõ ràng, lôi cuốn, linh hoạt, không đọc đều như bản tin.',
    'Tự nhiên đời thường': 'Nhịp thoại tự nhiên, gần gũi như giao tiếp ngoài đời.',
}

# ── 21 EMOTIONS (§09) ────────────────────────────────────────────────────────
EMOTIONS = (
    'Bình thường', 'Vui vẻ', 'Hạnh phúc', 'Ngại ngùng', 'Dịu dàng', 'Yêu thương',
    'Buồn bã', 'Tức giận', 'Đau khổ', 'Lo lắng', 'Ngạc nhiên', 'Nghi ngờ',
    'Lạnh lùng', 'Mỉa mai', 'Khinh thường', 'Quyền lực', 'Hài hước', 'Sợ hãi',
    'Bí ẩn', 'Thì thầm', 'Quát lớn',
)

SYNC_MODES = (
    'Giữ nguyên video (Khuyến nghị)',
    'Điều chỉnh video theo giọng',
    'Đồng bộ thông minh',
)

ORIG_AUDIO_MODES = (
    'Giữ nhạc nền — Loại giọng gốc',
    'Giữ toàn bộ âm thanh gốc',
    'Chỉ giọng lồng tiếng',
    'Tùy chỉnh chuyên nghiệp',
)

THREAD_CHOICES = ('Auto', '1', '2', '4', '8', '12', '16')

# ── TWO OFFICIAL DM TUN VN CHARACTER PROFILES (§06) ──────────────────────────
BRAND_PROFILES = {
    'DM_MALE_01': {
        'id': 'DM_MALE_01',
        'name': 'Minh Khôi – Thanh niên thanh tú',
        'gender': 'male',
        'default_map': {
            'Microsoft Edge Neural TTS': 'vi-VN-NamMinhNeural',
            'Google Gemini TTS': 'Charon',
            'OpenAI TTS': 'ash',
            'Piper TTS (Local)': 'ngochuyen1-manh_dung',
            'VieNeu-TTS v3 (Local)': 'Hải Đăng',
            'KorvaTTS (Local)': 'hoang_nam',
            'Kokoro Vietnamese (Local)': 'hung_thinh',
            'Windows System TTS (Offline)': '',
        },
    },
    'DM_FEMALE_01': {
        'id': 'DM_FEMALE_01',
        'name': 'An Nhiên – Cô gái hoạt ngôn',
        'gender': 'female',
        'default_map': {
            'Microsoft Edge Neural TTS': 'vi-VN-HoaiMyNeural',
            'Google Gemini TTS': 'Aoede',
            'OpenAI TTS': 'coral',
            'Piper TTS (Local)': 'ngoc-huyen',
            'VieNeu-TTS v3 (Local)': 'Ngọc Linh',
            'KorvaTTS (Local)': 'khanh_vy',
            'Kokoro Vietnamese (Local)': 'diem_trinh',
            'Windows System TTS (Offline)': '',
        },
    },
}


def _build_piper_voice_entries():
    scanned = LTH.PIPER_ENGINE.scan_voices()
    if scanned:
        return [
            {'id': v['id'], 'name': v['label'], 'gender': v['gender'], 'lang': 'vi-VN', 'style': f"Offline • {v['size_mb']}MB"}
            for v in scanned
        ]
    return [
        {'id': 'vi_VN-vais1000-medium', 'name': 'VAIS1000 Medium [Chưa cài đặt]', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Offline'},
        {'id': 'vi_VN-vivos-x_low', 'name': 'VIVOS xLow [Chưa cài đặt]', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Offline'},
    ]


def _build_windows_voice_entries(allow_subprocess=False):
    scanned = LTH.WIN_TTS_ENGINE.scan_voices(allow_subprocess=allow_subprocess)
    if scanned:
        return [
            {'id': v['id'], 'name': v['label'], 'gender': v['gender'], 'lang': v['culture'], 'style': 'Offline OS'}
            for v in scanned
        ]
    return [{'id': '', 'name': 'Đang tải giọng Windows TTS… (nhấn ↻ để quét)', 'gender': 'female', 'lang': '', 'style': 'Offline OS'}]


def _build_vieneu_voice_entries():
    entries = []
    # 10 Official TunVN Brand Voice Presets (§08) mapped to real VieNeu V3 Turbo voices
    for pr in LTH.TUNVN_VOICE_PRESETS:
        entries.append({
            'id': pr['base_voice'],
            'name': f"★ {pr['name']} ({pr['base_voice']} • {pr['region']})",
            'gender': pr['gender'],
            'lang': 'vi-VN',
            'style': f"TunVN Preset • {pr['speed']:.2f}x",
        })
    # Real 14 VieNeu-TTS V3 Turbo SDK preset voices (§07)
    base_14 = [
        ('Xuân Vĩnh', 'Xuân Vĩnh — Nam · Nam · Tự nhiên', 'male', 'Miền Nam'),
        ('Trúc Ly', 'Trúc Ly — Nữ · Bắc · Tự nhiên', 'female', 'Miền Bắc'),
        ('Minh Đức', 'Minh Đức — Nam · Bắc · Tin tức', 'male', 'Miền Bắc'),
        ('Phạm Tuyên', 'Phạm Tuyên — Nam · Bắc · Tự nhiên', 'male', 'Miền Bắc'),
        ('Thanh Bình', 'Thanh Bình — Nam · Bắc · Kể chuyện', 'male', 'Miền Bắc'),
        ('Thái Sơn', 'Thái Sơn — Nam · Nam · Kể chuyện', 'male', 'Miền Nam'),
        ('Minh Triết', 'Minh Triết — Nam · Nam · Tin tức', 'male', 'Miền Nam'),
        ('Quang Sơn', 'Quang Sơn — Nam · Trung · Tự nhiên', 'male', 'Miền Trung'),
        ('Đoan Trang', 'Đoan Trang — Nữ · Bắc · Tự nhiên', 'female', 'Miền Bắc'),
        ('Ngọc Linh', 'Ngọc Linh — Nữ · Bắc · Kể chuyện', 'female', 'Miền Bắc'),
        ('Mai Anh', 'Mai Anh — Nữ · Bắc · Tin tức', 'female', 'Miền Bắc'),
        ('Thục Đoan', 'Thục Đoan — Nữ · Nam · Kể chuyện', 'female', 'Miền Nam'),
        ('Thùy Dung', 'Thùy Dung — Nữ · Nam · Tin tức', 'female', 'Miền Nam'),
        ('Ngọc Trân', 'Ngọc Trân — Nữ · Trung · Tự nhiên', 'female', 'Miền Trung'),
    ]
    for vid, disp, gen, reg in base_14:
        entries.append({'id': vid, 'name': f'{disp}  [Offline 48kHz]', 'gender': gen, 'lang': 'vi-VN', 'style': reg})
    return entries


# ── REAL TTS PROVIDERS & VERIFIED VOICE CATALOG (§03, §04, §05, §07, §08) ────
PROVIDER_CATALOG = {
    'VieNeu-TTS v3 (Local)': {
        'models': ['pnnbao-ump/VieNeu-TTS-v3-Turbo (ONNX 48kHz)'],
        'supports_emotion': False,
        'supports_pitch': True,
        'quota_unit': 'OFFLINE • 48 kHz • Không cần API',
        'voices': _build_vieneu_voice_entries(),
    },
    'KorvaTTS (Local)': {
        'models': ['korvatts-vi-local'],
        'supports_emotion': False,
        'supports_pitch': True,
        'quota_unit': 'OFFLINE • Hai giọng Hoàng Nam / Khánh Vy',
        'voices': [
            {'id': 'hoang_nam', 'name': 'Hoàng Nam (Nam • KorvaTTS mặc định)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'khanh_vy', 'name': 'Khánh Vy (Nữ • KorvaTTS mặc định)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'gia_bao', 'name': 'Gia Bảo (Nam • KorvaTTS)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'huu_dat', 'name': 'Hữu Đạt (Nam • KorvaTTS)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'quang_huy', 'name': 'Quang Huy (Nam • KorvaTTS)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'thanh_phong', 'name': 'Thanh Phong (Nam • KorvaTTS)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'bao_kim', 'name': 'Bảo Kim (Nữ • KorvaTTS)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'ngoc_huyen', 'name': 'Ngọc Huyền (Nữ • KorvaTTS)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'phuong_linh', 'name': 'Phương Linh (Nữ • KorvaTTS)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Offline'},
            {'id': 'quynh_nhu', 'name': 'Quỳnh Như (Nữ • KorvaTTS)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Offline'},
        ],
    },
    'Piper TTS (Local)': {
        'models': ['piper-onnx-local'],
        'supports_emotion': False,
        'supports_pitch': True,
        'quota_unit': 'OFFLINE • Siêu nhẹ CPU',
        'voices': _build_piper_voice_entries(),
    },
    'Kokoro Vietnamese (Local)': {
        'models': ['kokoro-vi-v1.0-onnx'],
        'supports_emotion': False,
        'supports_pitch': True,
        'quota_unit': 'Miễn phí Local • Offline',
        'voices': [
            {'id': 'diem_trinh', 'name': 'Diễm Trinh (Nữ • Kokoro VI)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Local'},
            {'id': 'hung_thinh', 'name': 'Hưng Thịnh (Nam • Kokoro VI)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Local'},
            {'id': 'mai_linh', 'name': 'Mai Linh (Nữ • Kokoro VI)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Local'},
        ],
    },
    'Windows System TTS (Offline)': {
        'models': ['windows-sapi-offline'],
        'supports_emotion': False,
        'supports_pitch': False,
        'quota_unit': 'Miễn phí Local • Windows OS',
        'voices': _build_windows_voice_entries(),
    },
    'Microsoft Edge Neural TTS': {
        'models': ['edge-neural-vi-vn'],
        'supports_emotion': False,
        'supports_pitch': True,
        'quota_unit': 'Trực tuyến miễn phí (Microsoft Neural)',
        'voices': [
            {'id': 'vi-VN-NamMinhNeural', 'name': 'Nam Minh (Việt Nam • Nam)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Thanh lịch, ấm áp'},
            {'id': 'vi-VN-HoaiMyNeural', 'name': 'Hoài My (Việt Nam • Nữ)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Trong trẻo, hoạt ngôn'},
            {'id': 'en-US-GuyNeural', 'name': 'Guy (English • Male)', 'gender': 'male', 'lang': 'en-US', 'style': 'Natural'},
            {'id': 'en-US-AriaNeural', 'name': 'Aria (English • Female)', 'gender': 'female', 'lang': 'en-US', 'style': 'Expressive'},
        ],
    },
    'Google Gemini TTS': {
        'models': ['gemini-3.8-flash-tts', 'gemini-3.8-flash-lite-tts'],
        'supports_emotion': True,
        'supports_pitch': False,
        'quota_unit': 'Cần API Key (Google AI Studio)',
        'voices': [
            {'id': 'Charon', 'name': 'Charon (Nam • Ấm, thanh lịch)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Diễn xuất'},
            {'id': 'Puck', 'name': 'Puck (Nam • Trẻ trung, năng động)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Hoạt ngôn'},
            {'id': 'Fenrir', 'name': 'Fenrir (Nam • Trầm, quyền lực)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Tổng tài'},
            {'id': 'Orus', 'name': 'Orus (Nam • Đĩnh đạc)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Cổ trang'},
            {'id': 'Aoede', 'name': 'Aoede (Nữ • Trong trẻo, hoạt ngôn)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Hoạt ngôn'},
            {'id': 'Kore', 'name': 'Kore (Nữ • Dịu dàng, cảm xúc)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Ngôn tình'},
            {'id': 'Leda', 'name': 'Leda (Nữ • Thanh lịch, sắc sảo)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Hiện đại'},
            {'id': 'Zephyr', 'name': 'Zephyr (Nữ • Nhẹ nhàng, kể chuyện)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Kể chuyện'},
        ],
    },
    'OpenAI TTS': {
        'models': ['gpt-4o-mini-tts', 'tts-1', 'tts-1-hd'],
        'supports_emotion': True,
        'supports_pitch': False,
        'quota_unit': 'Cần API Key (OpenAI)',
        'voices': [
            {'id': 'ash', 'name': 'Ash (Nam • Trẻ, rõ nét)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Tự nhiên'},
            {'id': 'echo', 'name': 'Echo (Nam • Ấm áp)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Kể chuyện'},
            {'id': 'onyx', 'name': 'Onyx (Nam • Trầm, mạnh)', 'gender': 'male', 'lang': 'vi-VN', 'style': 'Tổng tài'},
            {'id': 'coral', 'name': 'Coral (Nữ • Hoạt ngôn, duyên dáng)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Hoạt ngôn'},
            {'id': 'nova', 'name': 'Nova (Nữ • Trong sáng)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Ngôn tình'},
            {'id': 'sage', 'name': 'Sage (Nữ • Dịu dàng)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Tâm lý'},
            {'id': 'shimmer', 'name': 'Shimmer (Nữ • Nhẹ nhàng)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Kể chuyện'},
            {'id': 'alloy', 'name': 'Alloy (Trung tính • Cân bằng)', 'gender': 'female', 'lang': 'vi-VN', 'style': 'Review phim'},
        ],
    },
}


# ── INPUT SANITIZER & EMOTION / SPEAKER ANALYZER (§03, §07, §09) ─────────────
_RE_CJK = re.compile(r'[\u4e00-\u9fff]')
_RE_JSON_LEAK = re.compile(r'^\s*[\{\[]\s*"(?:cues|cueId|translatedText|dubbingText|error)"', re.I)
_RE_TS_ONLY = re.compile(r'^\s*\d{1,2}:\d{2}(?::\d{2})?(?:[.,]\d{1,3})?\s*(?:-->|-)\s*\d{1,2}:\d{2}')
_RE_TAGS = re.compile(r'\[[^\]]{1,40}\]')
_RE_SPK_PFX = re.compile(r'^\s*(?:NV\d+|Nam|Nữ|Speaker\s*\d+|Nhân vật\s*\d+)\s*[:：\-]\s*', re.I)


def pick_cue_tts_text(c: dict) -> str:
    """Priority (§03): 1. manual dubbingText -> 2. translated/subtitle text."""
    dub = (c.get('dub') or '').strip()
    if dub:
        return dub
    return (c.get('text') or '').strip()


def validate_tts_text(raw_text: str):
    """Sanitize & validate text before TTS (§03). Returns (ok, clean_text, error_reason)."""
    t = (raw_text or '').strip()
    if not t:
        return False, '', 'Câu trống'
    if _RE_JSON_LEAK.search(t):
        return False, '', 'Phát hiện dữ liệu JSON thô — chặn đọc vào TTS'
    if _RE_TS_ONLY.search(t):
        return False, '', 'Phát hiện timestamp/dữ liệu kỹ thuật'
    if 'http 429' in t.lower() or 'insufficient_quota' in t.lower() or 'traceback (most recent' in t.lower():
        return False, '', 'Phát hiện thông báo lỗi API — chặn đọc vào TTS'
    # Strip non-spoken acting tags & speaker prefixes
    t = _RE_TAGS.sub(' ', t)
    t = _RE_SPK_PFX.sub('', t)
    t = re.sub(r'[`*_#]+', '', t)
    t = ' '.join(t.split()).strip()
    if not t:
        return False, '', 'Không còn lời thoại sau khi làm sạch nhãn kỹ thuật'
    if _RE_CJK.search(t):
        return False, t, 'Chưa dịch sang tiếng Việt (còn ký tự tiếng Trung)'
    return True, t, ''


def infer_cue_gender(c: dict, role_gender_map: dict) -> str:
    """Consistent character gender resolution (§07 — NEVER alternates blindly on even/odd lines!)."""
    g = (c.get('gender') or '').strip().lower()
    if g in ('male', 'nam', 'm'):
        return 'male'
    if g in ('female', 'nữ', 'nu', 'f'):
        return 'female'
    role = (c.get('speaker_id') or c.get('role') or 'NV1').strip()
    if role in role_gender_map:
        return role_gender_map[role]
    low_r = role.lower()
    if any(k in low_r for k in ('nữ', 'nu', 'female', 'cô', 'chị', 'mẹ', 'bà', 'nàng', 'nv2', 'speaker_02', 'speaker_04')) or low_r == 'b':
        role_gender_map[role] = 'female'
        return 'female'
    role_gender_map[role] = 'male'
    return 'male'


def analyze_cue_emotion(text: str, default_emotion='Bình thường') -> str:
    """Lightweight deterministic Vietnamese cue emotion analyzer (§09)."""
    if default_emotion != 'Bình thường':
        return default_emotion
    low = (text or '').lower()
    if any(k in low for k in ('cút', 'im đi', 'tức chết', 'khốn nạn', 'đồ điên')) or '!!' in low:
        return 'Tức giận'
    if any(k in low for k in ('xin lỗi', 'đau quá', 'khóc', 'buồn', 'tạm biệt', 'đừng bỏ')):
        return 'Buồn bã'
    if any(k in low for k in ('yêu anh', 'yêu em', 'thương em', 'dịu dàng', 'nhớ anh', 'nhớ em')):
        return 'Yêu thương'
    if any(k in low for k in ('trời ơi', 'thật sao', 'không thể nào', 'cái gì')):
        return 'Ngạc nhiên'
    if any(k in low for k in ('sợ quá', 'cứu tôi', 'nguy hiểm', 'đừng lại gần')):
        return 'Sợ hãi'
    if any(k in low for k in ('haha', 'buồn cười', 'đùa thôi')):
        return 'Vui vẻ'
    if any(k in low for k in ('suỵt', 'nói nhỏ', 'đừng để ai nghe')):
        return 'Thì thầm'
    return 'Bình thường'


# ── SMART SHA-256 AUDIO CACHE & CHECKPOINT (§17) ─────────────────────────────
def build_tts_cache_key(text, provider, model_id, voice_id, role, speed, pitch, emotion, genre) -> str:
    payload = json.dumps([
        text, provider, model_id, voice_id, role,
        round(float(speed), 2), round(float(pitch), 1), emotion, genre,
    ], ensure_ascii=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def get_cached_wav(cache_key: str):
    p = TTS_CACHE_DIR / f'{cache_key}.wav'
    if p.is_file() and p.stat().st_size > 128:
        dur = measure_wav_ms(p)
        if dur > 40:
            return p, dur
    return None, 0


def measure_wav_ms(path: Path) -> int:
    try:
        with wave.open(str(path), 'rb') as wf:
            frames = wf.getnframes()
            rate = wf.getframerate() or 24000
            return int(round(frames * 1000.0 / rate))
    except Exception:
        return 0


def load_voice_prefs() -> dict:
    has_vn = LTH.VIENEU_ENGINE.is_available()
    defaults = {
        'provider': 'VieNeu-TTS v3 (Local)' if has_vn else 'Microsoft Edge Neural TTS',
        'model': 'pnnbao-ump/VieNeu-TTS-v3-Turbo (ONNX 48kHz)' if has_vn else 'edge-neural-vi-vn',
        'voice_main': 'Xuân Vĩnh' if has_vn else 'vi-VN-NamMinhNeural',
        'dual_voice': True,
        'voice_male': 'Xuân Vĩnh' if has_vn else 'vi-VN-NamMinhNeural',
        'voice_female': 'Trúc Ly' if has_vn else 'vi-VN-HoaiMyNeural',
        'genre': 'Tự động phân tích',
        'auto_emotion': True,
        'emotion': 'Bình thường',
        'emotion_intensity': 65,
        'threads': 'Auto',
        'speed': 1.00,
        'pitch': 0.0,
        'vol_orig': 65,
        'vol_dub': 100,
        'merge_track': True,
        'sync_video': False,
        'sync_mode': SYNC_MODES[0],
        'orig_audio_mode': ORIG_AUDIO_MODES[0],
        'save_default': True,
        'favorites': ['vi-VN-NamMinhNeural', 'vi-VN-HoaiMyNeural'],
    }
    if TTS_PREFS_PATH.is_file():
        try:
            raw = json.loads(TTS_PREFS_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k in defaults:
                    if k in raw:
                        defaults[k] = raw[k]
                old_mode = str(raw.get('orig_audio_mode', ''))
                defaults['orig_audio_mode'] = BSM.routing_mode_label(defaults['orig_audio_mode'])
                if old_mode == 'Giảm âm thanh gốc (10%)' and int(defaults.get('vol_orig', 65)) == 10:
                    defaults['vol_orig'] = 65
        except Exception:
            pass
    return defaults


def save_voice_prefs(prefs: dict):
    TTS_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    safe = {k: v for k, v in prefs.items() if 'key' not in k.lower() and 'token' not in k.lower()}
    tmp = TTS_PREFS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(TTS_PREFS_PATH)


def save_checkpoint(data: dict):
    TTS_CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = TTS_CHECKPOINT_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(TTS_CHECKPOINT_PATH)


def load_checkpoint() -> dict:
    if TTS_CHECKPOINT_PATH.is_file():
        try:
            d = json.loads(TTS_CHECKPOINT_PATH.read_text(encoding='utf-8'))
            return d if isinstance(d, dict) else {}
        except Exception:
            pass
    return {}


def clear_checkpoint():
    if TTS_CHECKPOINT_PATH.is_file():
        TTS_CHECKPOINT_PATH.unlink(missing_ok=True)


# ── PROVIDER STATUS & SYNTHESIS BACKEND (§04, §14, §16) ──────────────────────
def provider_status(ui, provider_name: str, force: bool = False):
    """Return (ready_bool, status_text) with 30s TTL cache so opening/switching TTS tab stays instant (§06A)."""
    cache_key = f'tts_prov_status:{provider_name}'
    if not force:
        cached = AIR.GLOBAL_CACHE.get(cache_key)
        if cached is not None:
            return cached

    def _compute():
        if provider_name == 'VieNeu-TTS v3 (Local)':
            return (True, f'OFFLINE • Sẵn sàng 48kHz ({LTH.VIENEU_ENGINE._device_used})') if LTH.VIENEU_ENGINE.is_available() else (False, 'Chưa cài đặt (Thiếu SDK/trọng số VieNeu V3)')
        if provider_name == 'KorvaTTS (Local)':
            st = channels.backend_status('korva')
            return (True, f"OFFLINE • Sẵn sàng ({st['size_mb']} MB)") if st['installed'] else (False, 'Chưa cài đặt — bấm Quản lý model để cài KorvaTTS')
        if provider_name == 'Kokoro Vietnamese (Local)':
            st = channels.backend_status('kokoro')
            return (True, f"OFFLINE • Sẵn sàng ({st['size_mb']} MB)") if st['installed'] else (False, 'Chưa cài đặt — bấm Quản lý model để cài Kokoro Vietnamese')
        if provider_name == 'Piper TTS (Local)':
            return (True, f'OFFLINE • Sẵn sàng ({len(LTH.PIPER_ENGINE.scan_voices())} giọng)') if LTH.PIPER_ENGINE.is_available() else (False, 'NOT INSTALLED (Chưa tải model Piper vi_VN)')
        if provider_name == 'Windows System TTS (Offline)':
            vs = LTH.WIN_TTS_ENGINE.scan_voices(force=force, allow_subprocess=force)
            if vs:
                return (True, f'OFFLINE • Windows OS ({len(vs)} giọng)')
            return (True, 'OFFLINE • Windows OS (nhấn ↻ để quét giọng)')
        if provider_name == 'Microsoft Edge Neural TTS':
            return (True, 'FREE TIER • Trực tuyến (Microsoft Neural)') if (_EDGE_TTS_SPEC is not None or edge_tts is not None) else (False, 'UNAVAILABLE (chưa cài edge-tts)')
        if provider_name == 'Google Gemini TTS':
            if getattr(ui, 'gemini', None) and ui.gemini.has_key:
                return True, 'ONLINE • Đã kết nối Google API'
            return False, 'Chưa cấu hình (Thiếu Google API Key)'
        if provider_name == 'OpenAI TTS':
            ok = bool(ui.keys.get('OpenAI', os.getenv('OPENAI_API_KEY', '')).strip())
            return (True, 'PAID • Đã kết nối OpenAI API') if ok else (False, 'Chưa cấu hình (Thiếu OpenAI API Key)')
        return False, 'UNAVAILABLE'

    res = _compute()
    # Online API-key providers use short 5s TTL so newly added keys show up quickly; local providers use 45s TTL
    ttl = 5.0 if provider_name in ('Google Gemini TTS', 'OpenAI TTS') else 45.0
    AIR.GLOBAL_CACHE.set(cache_key, res, ttl_s=ttl)
    return res


def _ffmpeg_convert_and_fit(src_audio: Path, dst_wav: Path, target_ms: int = 0,
                            speed: float = 1.0, pitch_st: float = 0.0, sync_mode: str = '',
                            out_sr: int = 48000, scheduler=None, cancel_mgr=None):
    """Preserve high-fidelity 48kHz mono WAV, trim gentle leading silence (NEVER cuts final syllable!),
    and apply pitch-preserving tempo fit (0.90x..1.12x preferred, 1.20x max §14) via bounded FFmpeg semaphore."""
    sr = int(out_sr or 48000)
    af = ['silenceremove=start_periods=1:start_silence=0.03:start_threshold=-48dB:detection=peak']
    if abs(pitch_st) >= 0.2:
        factor = 2.0 ** (pitch_st / 12.0)
        af.append(f'asetrate={sr}*{factor:.4f},aresample={sr},atempo={1.0/factor:.4f}')
    if abs(speed - 1.0) >= 0.02:
        sp = max(0.5, min(2.0, float(speed)))
        af.append(f'atempo={sp:.3f}')

    def _run_cmd(cmd):
        if scheduler is not None:
            cp = scheduler.run_ffmpeg(cmd, cancel_mgr=cancel_mgr, timeout=60.0)
            if cp.returncode != 0:
                raise RuntimeError(f'FFmpeg lỗi mã {cp.returncode}')
        else:
            subprocess.run(cmd, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))

    tmp1 = dst_wav.with_suffix('.tmp1.wav')
    cmd = [
        'ffmpeg', '-y', '-nostdin', '-v', 'error', '-i', str(src_audio),
        '-af', ','.join(af), '-ar', str(sr), '-ac', '1', '-c:a', 'pcm_s16le', str(tmp1),
    ]
    _run_cmd(cmd)

    actual_ms = measure_wav_ms(tmp1)
    # Gentle auto-fit if synthesized clip exceeds target slot (0.90x..1.12x preferred, max 1.20x — NEVER 1.5x/2.0x!)
    if target_ms > 200 and actual_ms > target_ms * 1.04 and 'Điều chỉnh video' not in (sync_mode or ''):
        needed = min(1.20, max(1.0, actual_ms / float(target_ms)))
        if needed >= 1.03:
            cmd2 = [
                'ffmpeg', '-y', '-nostdin', '-v', 'error', '-i', str(tmp1),
                '-af', f'atempo={needed:.3f}', '-ar', str(sr), '-ac', '1', '-c:a', 'pcm_s16le', str(dst_wav),
            ]
            _run_cmd(cmd2)
            tmp1.unlink(missing_ok=True)
            return measure_wav_ms(dst_wav)

    tmp1.replace(dst_wav)
    return actual_ms


def synthesize_one_cue(ui, text: str, provider: str, model_id: str, voice_id: str,
                       dst_wav: Path, speed=1.0, pitch_st=0.0, emotion='Bình thường',
                       genre='Tự động phân tích', target_ms=0, sync_mode='',
                       scheduler=None, cancel_mgr=None) -> int:
    """Synthesize a single cue via the selected real provider (with Vietnamese TTS normalizer §17)."""
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    text = VTN.normalize_vn_tts_text(text)
    if not text:
        raise ValueError('Nội dung lồng tiếng trống sau khi chuẩn hóa.')

    if provider == 'VieNeu-TTS v3 (Local)':
        # Fast path: when speed==1.0, pitch==0.0, target_ms==0 (raw cache stage), write directly without extra FFmpeg pass!
        if target_ms == 0 and abs(float(speed) - 1.0) < 0.02 and abs(float(pitch_st)) < 0.15:
            _p, _sr = LTH.VIENEU_ENGINE.synthesize_to_wav(text, dst_wav, voice_id=voice_id or 'Xuân Vĩnh')
            return measure_wav_ms(dst_wav)
        tmp_raw = dst_wav.with_suffix('.vn3.wav')
        _p, sr = LTH.VIENEU_ENGINE.synthesize_to_wav(text, tmp_raw, voice_id=voice_id or 'Xuân Vĩnh')
        try:
            dur = _ffmpeg_convert_and_fit(
                tmp_raw, dst_wav, target_ms=target_ms, speed=speed, pitch_st=pitch_st,
                sync_mode=sync_mode, out_sr=sr, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )
        finally:
            tmp_raw.unlink(missing_ok=True)
        return dur
    if provider == 'Microsoft Edge Neural TTS':
        et = _ensure_edge_tts()
        if et is None:
            raise RuntimeError('Chưa cài thư viện edge-tts.')
        rate_pct = int(round((max(0.5, min(2.0, float(speed))) - 1.0) * 100))
        rate_s = f'{rate_pct:+d}%'
        pitch_hz = int(round(max(-6.0, min(6.0, float(pitch_st))) * 5))
        pitch_s = f'{pitch_hz:+d}Hz'
        tmp_mp3 = dst_wav.with_suffix('.edge.mp3')

        async def _run_edge():
            comm = et.Communicate(text, voice=voice_id, rate=rate_s, pitch=pitch_s)
            await comm.save(str(tmp_mp3))

        asyncio.run(_run_edge())
        if not tmp_mp3.is_file() or tmp_mp3.stat().st_size < 100:
            raise RuntimeError('Edge TTS không trả về dữ liệu âm thanh.')
        try:
            dur = _ffmpeg_convert_and_fit(
                tmp_mp3, dst_wav, target_ms=target_ms, speed=1.0, pitch_st=0.0,
                sync_mode=sync_mode, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )
        finally:
            tmp_mp3.unlink(missing_ok=True)
        return dur

    if provider == 'Google Gemini TTS':
        style_note = GENRE_ACTING_HINTS.get(genre, '')
        emo_note = f'Cảm xúc: {emotion}.' if emotion and emotion != 'Bình thường' else ''
        prompt_text = f'{style_note} {emo_note} Đọc tự nhiên: {text}'.strip() if (style_note or emo_note) else text
        tmp_raw = dst_wav.with_suffix('.gem.wav')
        ui.gemini.synthesize_tts(prompt_text, str(tmp_raw), model_id=model_id, voice_name=voice_id)
        try:
            dur = _ffmpeg_convert_and_fit(
                tmp_raw, dst_wav, target_ms=target_ms, speed=speed, pitch_st=pitch_st,
                sync_mode=sync_mode, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )
        finally:
            tmp_raw.unlink(missing_ok=True)
        return dur

    if provider == 'OpenAI TTS':
        key = ui.keys.get('OpenAI', os.getenv('OPENAI_API_KEY', '')).strip()
        if not key:
            raise RuntimeError('Thiếu OpenAI API Key.')
        rq = _ensure_requests()
        if rq is None:
            raise RuntimeError('Thiếu thư viện requests.')
        body = {'model': model_id or 'gpt-4o-mini-tts', 'voice': voice_id or 'ash', 'input': text, 'response_format': 'wav', 'speed': max(0.25, min(4.0, float(speed)))}
        if model_id == 'gpt-4o-mini-tts' and (emotion != 'Bình thường' or genre in GENRE_ACTING_HINTS):
            body['instructions'] = f"Phong cách: {genre}. Cảm xúc: {emotion}. {GENRE_ACTING_HINTS.get(genre, '')}".strip()
        resp = rq.post('https://api.openai.com/v1/audio/speech', json=body, headers={'Authorization': f'Bearer {key}'}, timeout=45)
        if resp.status_code == 429:
            raise RuntimeError('HTTP 429: Hết hạn mức OpenAI API (insufficient_quota).')
        if resp.status_code >= 400:
            raise RuntimeError(f'OpenAI TTS lỗi HTTP {resp.status_code}')
        tmp_raw = dst_wav.with_suffix('.oai.wav')
        tmp_raw.write_bytes(resp.content)
        try:
            dur = _ffmpeg_convert_and_fit(
                tmp_raw, dst_wav, target_ms=target_ms, speed=1.0, pitch_st=pitch_st,
                sync_mode=sync_mode, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )
        finally:
            tmp_raw.unlink(missing_ok=True)
        return dur

    if provider == 'Piper TTS (Local)':
        if target_ms == 0 and abs(float(pitch_st)) < 0.15:
            LTH.PIPER_ENGINE.synthesize_to_wav(text, dst_wav, voice_id=voice_id or 'ngoc-huyen', speed=speed)
            return measure_wav_ms(dst_wav)
        tmp_raw = dst_wav.with_suffix('.pip.wav')
        LTH.PIPER_ENGINE.synthesize_to_wav(text, tmp_raw, voice_id=voice_id or 'ngoc-huyen', speed=speed)
        try:
            dur = _ffmpeg_convert_and_fit(
                tmp_raw, dst_wav, target_ms=target_ms, speed=1.0, pitch_st=pitch_st,
                sync_mode=sync_mode, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )
        finally:
            tmp_raw.unlink(missing_ok=True)
        return dur

    if provider == 'Windows System TTS (Offline)':
        tmp_raw = dst_wav.with_suffix('.win.wav')
        LTH.WIN_TTS_ENGINE.synthesize_to_wav(text, tmp_raw, voice_name=voice_id, speed=speed)
        try:
            dur = _ffmpeg_convert_and_fit(
                tmp_raw, dst_wav, target_ms=target_ms, speed=1.0, pitch_st=pitch_st,
                sync_mode=sync_mode, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )
        finally:
            tmp_raw.unlink(missing_ok=True)
        return dur

    if provider in ('KorvaTTS (Local)', 'Kokoro Vietnamese (Local)'):
        eng_k = 'korva' if 'Korva' in provider else 'kokoro'
        with tempfile.TemporaryDirectory() as td:
            errs = channels.generate(eng_k, [{'id': 1, 'voice': voice_id, 'text': text}], Path(td), lambda _m: None)
            if errs:
                raise RuntimeError(str(next(iter(errs.values()))))
            tmp_raw = Path(td) / '0001.wav'
            return _ffmpeg_convert_and_fit(
                tmp_raw, dst_wav, target_ms=target_ms, speed=speed, pitch_st=pitch_st,
                sync_mode=sync_mode, scheduler=scheduler, cancel_mgr=cancel_mgr,
            )

    raise RuntimeError(f'Nguồn giọng không hỗ trợ: {provider}')


# ── SCOPE RESOLVER (§02 — ALWAYS READS FROM TIMELINE MODEL) ──────────────────
def resolve_tts_scope(ui, src_track: str, scope: str, line_from=1, line_to=999999,
                      time_from_ms=0, time_to_ms=99999999, role_filter='', failed_ids=None) -> list:
    """Resolve target subtitle cues directly from ui.m['clips'] in Timeline timestamp order (§02)."""
    all_cues = sorted(subtitles(ui.m, src_track), key=lambda x: (x['a'], x['b']))
    if not all_cues:
        return []
    if scope == 'Toàn bộ phụ đề':
        return all_cues
    if scope == 'Những dòng đang chọn':
        sel = set(getattr(ui, 'ids', set()) or set())
        if getattr(ui, 'sel', None):
            sel.add(ui.sel)
        picked = [c for c in all_cues if c['id'] in sel]
        return picked
    if scope == 'Từ dòng ... đến dòng ...':
        lo = max(1, int(line_from)) - 1
        hi = max(lo + 1, int(line_to))
        return all_cues[lo:hi]
    if scope == 'Theo khoảng thời gian':
        return [c for c in all_cues if c['b'] >= int(time_from_ms) and c['a'] <= int(time_to_ms)]
    if scope == 'Chỉ nhân vật đang chọn':
        return [c for c in all_cues if (c.get('speaker_id') or c.get('role') or 'NV1') == role_filter]
    if scope == 'Những câu chưa có giọng':
        existing_pairs = {
            a.get('pair') for a in ui.m['clips']
            if a['k'].startswith('A') and a.get('pair') and not a.get('obsolete') and not a.get('tts_stale')
        }
        return [c for c in all_cues if (c.get('pair') or c['id']) not in existing_pairs]
    if scope == 'Những câu đã chỉnh sửa':
        stale_pairs = {
            a.get('pair') for a in ui.m['clips']
            if a['k'].startswith('A') and a.get('pair') and (a.get('obsolete') or a.get('tts_stale'))
        }
        return [c for c in all_cues if c.get('manual') or (c.get('pair') in stale_pairs)]
    if scope == 'Chỉ chạy lại câu lỗi':
        fset = set(failed_ids or [])
        return [c for c in all_cues if c['id'] in fset]
    return all_cues


def preflight_summary(ui, cues: list, cfg: dict) -> dict:
    """Compute real pre-flight statistics quickly using single directory scan (never stat()s disk N times for 1,000 cues!)."""
    TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached_stems = set()
    for d in (TTS_CACHE_DIR, TD.TIMED_CACHE_DIR, TD.RAW_CACHE_DIR):
        try:
            if d.is_dir():
                with os.scandir(d) as it:
                    for entry in it:
                        if entry.name.endswith('.wav') and entry.is_file():
                            cached_stems.add(entry.name[:-4])
        except OSError:
            pass

    role_map = {}
    valid, untranslated, empty, cached_cnt, new_chars, total_chars = 0, 0, 0, 0, 0, 0
    existing_pairs = {a.get('pair') for a in ui.m['clips'] if a['k'].startswith('A') and a.get('pair')}
    has_voice_cnt = 0
    for c in cues:
        if (c.get('pair') or c['id']) in existing_pairs:
            has_voice_cnt += 1
        raw = pick_cue_tts_text(c)
        ok, clean, reason = validate_tts_text(raw)
        if not ok:
            if 'Chưa dịch' in reason:
                untranslated += 1
            else:
                empty += 1
            continue
        valid += 1
        total_chars += len(clean)
        gender = infer_cue_gender(c, role_map)
        vid = (cfg['voice_male'] if gender == 'male' else cfg['voice_female']) if cfg['dual_voice'] else cfg['voice_main']
        emo = analyze_cue_emotion(clean, cfg['emotion']) if cfg['auto_emotion'] else cfg['emotion']
        ck = build_tts_cache_key(clean, cfg['provider'], cfg['model'], vid, c.get('role', 'NV1'), cfg['speed'], cfg['pitch'], emo, cfg['genre'])
        spk_id = str(c.get('speaker_id') or c.get('role') or 'NV1')
        raw_ck = TD.build_raw_cache_key(
            clean, cfg['provider'], cfg['model'], 'v1', vid, 'vi-VN',
            cfg['speed'], cfg['pitch'], emo, cfg['genre'], speaker_id=spk_id,
        )
        if ck in cached_stems or raw_ck in cached_stems:
            cached_cnt += 1
        else:
            new_chars += len(clean)
    return {
        'total': len(cues), 'valid': valid, 'untranslated': untranslated, 'empty': empty,
        'already_voiced': has_voice_cnt, 'cached': cached_cnt, 'to_generate': max(0, valid - cached_cnt),
        'total_chars': total_chars, 'new_chars': new_chars,
    }


# ── ASYNC MULTI-WORKER DUBBING RUNNER (§16, §17, §19, §20, §21) ──────────────
class VoiceStudioRunner:
    """Bounded adaptive-concurrency TTS pipeline with SHA-256 cache, checkpoint, cooperative Pause/Cancel & Timeline commit."""

    def __init__(self, ui, cfg: dict, cues: list, on_progress=None, on_done=None, on_error=None):
        self.ui = ui
        self.cfg = dict(cfg)
        self.cues = list(cues)
        self.on_progress = on_progress
        self.on_done = on_done
        self.on_error = on_error
        self.rt = AIR.get_runtime(ui)
        self.job_id = C.uid()
        self.cancel_mgr = AIR.CancellationManager(job_id=self.job_id)
        self.cancel_ev = self.cancel_mgr.cancel_ev
        self.pause_ev = self.cancel_mgr.pause_ev
        self.state = AIR.JobState.READY
        self.running = False
        self.t0 = 0.0
        self.session_token = AIR.ResultManager.capture_session_token(ui)
        self._last_emit_ts = 0.0
        self._last_progress_snap = {
            'step': 0, 'pct': 0.0, 'stage': '',
            'stats': {'total': len(self.cues), 'done': 0, 'ok': 0, 'cached': 0, 'failed': 0, 'review': 0, 'active': 0, 'pending': len(self.cues), 'elapsed': 0.0, 'eta': 0.0},
            'paused': False,
        }

    def cancel(self):
        self.state = AIR.JobState.CANCELLING
        self.rt.set_state('tts', self.state)
        self.cancel_mgr.cancel()

    def pause(self):
        if self.running and not self.cancel_ev.is_set():
            self.cancel_mgr.pause()
            self.state = AIR.JobState.PAUSED
            self.rt.set_state('tts', self.state)
            snap = self._last_progress_snap
            self._emit(5, snap.get('pct', 0.0), '⏸ Đang tạm dừng tạo giọng…', snap.get('stats', {}), force=True)

    def resume(self):
        if self.running and self.pause_ev.is_set():
            self.cancel_mgr.resume()
            self.state = AIR.JobState.RUNNING
            self.rt.set_state('tts', self.state)
            snap = self._last_progress_snap
            self._emit(5, snap.get('pct', 0.0), '▶ Đang tiếp tục tạo giọng…', snap.get('stats', {}), force=True)

    def toggle_pause(self) -> bool:
        if self.pause_ev.is_set():
            self.resume()
            return False
        self.pause()
        return True

    @property
    def is_paused(self) -> bool:
        return self.cancel_mgr.is_paused

    def start(self):
        self.rt.register_job('tts', self, self.cancel_mgr, job_id=self.job_id)
        self.running = True
        self.state = AIR.JobState.INITIALIZING
        self.t0 = time.monotonic()
        threading.Thread(target=self._run, name=f'dm_voice_studio_{self.job_id[:6]}', daemon=True).start()

    def _emit(self, step_idx, pct, stage_text, stats_dict, force=False):
        now = time.monotonic()
        if stage_text:
            AIR.GLOBAL_LOG_WRITER.write('tts', stage_text)
        snap = dict(stats_dict) if isinstance(stats_dict, dict) else {}
        cap_pct = min(99.0, float(pct)) if (self.running and step_idx < 8) else float(pct)
        self._last_progress_snap = {
            'step': step_idx, 'pct': cap_pct, 'stage': stage_text,
            'stats': snap, 'paused': self.cancel_mgr.is_paused,
        }
        if not self.on_progress:
            return
        if not force and (now - self._last_emit_ts) < 0.12:  # ~8 Hz throttle (§07)
            return
        self._last_emit_ts = now
        self.ui.q.put(lambda si=step_idx, pc=cap_pct, st=stage_text, sn=snap: self.on_progress(si, pc, st, sn))

    def _worker_count(self) -> int:
        return self.rt.scheduler.recommend_tts_concurrency(
            self.cfg.get('provider', ''),
            str(self.cfg.get('threads', 'Auto')),
        )

    def _run(self):
        if not self.t0:
            self.t0 = time.monotonic()
        self.running = True
        self.state = AIR.JobState.RUNNING
        self.rt.set_state('tts', self.state)
        TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        out_dir = TTS_OUT_ROOT / C.uid()
        out_dir.mkdir(parents=True, exist_ok=True)
        cfg = self.cfg
        total = len(self.cues)
        stats = {
            'total': total, 'done': 0, 'ok': 0, 'cached': 0, 'failed': 0,
            'review': 0, 'active': 0, 'pending': total, 'elapsed': 0.0, 'eta': 0.0,
        }
        role_map = {}
        results = {}     # cue_id -> dict(wav, dur_ms, voice_id, gender, emotion, needs_review, note, state)
        errors = []      # list of dict(idx, cue, code, reason, state)
        quota_hit = threading.Event()

        def _refresh_timing_and_pct():
            stats['elapsed'] = time.monotonic() - self.t0
            stats['pending'] = max(0, total - stats['done'] - stats['active'])
            done_n = stats['done']
            if done_n > 0 and done_n < total:
                stats['eta'] = (stats['elapsed'] / done_n) * (total - done_n)
            else:
                stats['eta'] = 0.0
            # Exact honest percentage (§11: 32/38 = 84.2%, NEVER 77%!)
            return round(100.0 * done_n / max(1, total), 1)

        try:
            self._emit(1, 0.0, 'Giai đoạn 1/3: Kiểm tra nguồn giọng & giải phóng VRAM thừa…', stats, force=True)
            if cfg['provider'] in ('VieNeu-TTS v3 (Local)', 'KorvaTTS (Local)', 'Kokoro Vietnamese (Local)'):
                self.rt.scheduler.release_vram_if_pressure(keep_domain='tts')
                TD.release_ollama_vram_if_idle()
            ready, st_msg = provider_status(self.ui, cfg['provider'], force=True)
            if not ready:
                raise RuntimeError(f"MODEL_NOT_FOUND: Nguồn giọng chưa sẵn sàng: {st_msg}")
            self._emit(2, 0.0, f"Giai đoạn 1/3: {cfg['provider']} ({st_msg})", stats, force=True)

            # Prepare sanitized job descriptors with persistent SpeakerVoiceRegistry & non-overlap window (§05, §08)
            import audio_health as _AH
            spk_reg = _AH.SpeakerVoiceRegistry(self.ui.m)
            jobs = []
            for idx, c in enumerate(self.cues, 1):
                raw = pick_cue_tts_text(c)
                ok, clean, reason = validate_tts_text(raw)
                inferred_g = infer_cue_gender(c, role_map)
                if not ok:
                    code, r_msg = TD.classify_tts_error(reason)
                    errors.append({'idx': idx, 'cue': c, 'code': code, 'reason': r_msg, 'state': 'FAILED'})
                    TD.log_cue_telemetry({
                        'cue_id': c['id'], 'start_ms': c['a'], 'end_ms': c['b'],
                        'model': cfg['model'], 'voice_id': '', 'chars': len(raw or ''),
                        'target_ms': max(1, c['b'] - c['a']), 'actual_ms': 0,
                        'state': 'FAILED', 'error_code': code, 'error_msg': r_msg,
                    })
                    stats['failed'] += 1
                    stats['done'] += 1
                    continue
                dub_clean = VTN.normalize_vn_tts_text(clean)
                if not dub_clean:
                    errors.append({'idx': idx, 'cue': c, 'code': 'EMPTY_TEXT', 'reason': 'Nội dung đọc trống sau chuẩn hóa.', 'state': 'FAILED'})
                    stats['failed'] += 1
                    stats['done'] += 1
                    continue
                vid, gender = spk_reg.resolve_voice_for_cue(
                    c,
                    default_voice=cfg['voice_main'],
                    dual_voice=bool(cfg['dual_voice']),
                    voice_male=cfg['voice_male'],
                    voice_female=cfg['voice_female'],
                    inferred_gender=inferred_g,
                )
                emo = analyze_cue_emotion(dub_clean, cfg['emotion']) if cfg['auto_emotion'] else cfg['emotion']
                target_ms, avail_ms = _AH.compute_non_overlapping_window(self.cues, idx - 1, safety_gap_ms=40)
                fit_ms = max(200, min(avail_ms, max(target_ms, min(avail_ms, target_ms + 250))))
                spk_id = str(c.get('speaker_id') or c.get('role') or 'NV1')
                raw_ck = TD.build_raw_cache_key(
                    dub_clean, cfg['provider'], cfg['model'], 'v1', vid, 'vi-VN',
                    cfg['speed'], cfg['pitch'], emo, cfg['genre'],
                    speaker_id=spk_id, preset=str(cfg.get('preset', '')),
                )
                timed_ck = TD.build_timed_cache_key(raw_ck, fit_ms, cfg.get('sync_mode', ''))
                jobs.append((idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, fit_ms))

            pct_now = _refresh_timing_and_pct()
            self._emit(4, pct_now, f'Giai đoạn 2/3: Đang tạo giọng ({stats["done"]}/{total} • {pct_now:.1f}%)…', stats, force=True)

            lock = threading.Lock()
            is_batch_isolated = cfg['provider'] in ('KorvaTTS (Local)', 'Kokoro Vietnamese (Local)')

            def _finalize_cue_from_raw(idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms, raw_wav_p, infer_ms, was_cached, retries):
                t_ff0 = time.perf_counter()
                dst = out_dir / f'{idx:04d}_{c["id"]}.wav'
                timed_cache_p = TD.TIMED_CACHE_DIR / f'{timed_ck}.wav'
                TD.TIMED_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                # Fast in-memory edge-silence trim + optional 0.90x-1.15x time-stretch (§08, §09)
                trim_tmp = dst.with_suffix('.trim.wav')
                fit_tmp = dst.with_suffix('.fit.wav')
                trim_dur, trim_sr = TD.trim_wav_edges_in_memory(raw_wav_p, trim_tmp)
                if trim_dur > 0:
                    ratio = TD.compute_safe_atempo(trim_dur, target_ms, 0.90, 1.15)
                    if abs(ratio - 1.0) <= 0.02 and abs(float(cfg['pitch'])) < 0.05:
                        _AH.atomic_copy_to_cache(trim_tmp, timed_cache_p, key=timed_ck)
                        dur_ms = trim_dur
                    else:
                        dur_ms = _ffmpeg_convert_and_fit(
                            trim_tmp, fit_tmp, target_ms=target_ms, speed=1.0,
                            pitch_st=cfg['pitch'], sync_mode=cfg.get('sync_mode', ''), out_sr=trim_sr,
                            scheduler=self.rt.scheduler, cancel_mgr=self.cancel_mgr,
                        )
                        _AH.atomic_copy_to_cache(fit_tmp, timed_cache_p, key=timed_ck)
                        fit_tmp.unlink(missing_ok=True)
                    trim_tmp.unlink(missing_ok=True)
                else:
                    dur_ms = _ffmpeg_convert_and_fit(
                        raw_wav_p, fit_tmp, target_ms=target_ms, speed=cfg['speed'],
                        pitch_st=cfg['pitch'], sync_mode=cfg.get('sync_mode', ''),
                        scheduler=self.rt.scheduler, cancel_mgr=self.cancel_mgr,
                    )
                    _AH.atomic_copy_to_cache(fit_tmp, timed_cache_p, key=timed_ck)
                    fit_tmp.unlink(missing_ok=True)
                ffmpeg_ms = (time.perf_counter() - t_ff0) * 1000.0
                health = _AH.check_wav_health(timed_cache_p)
                if not health.ok:
                    try:
                        timed_cache_p.unlink(missing_ok=True)
                    except OSError:
                        pass
                    raise RuntimeError(f'{health.error_code}: {health.error_msg}')
                real_dur = health.duration_ms
                shutil.copyfile(timed_cache_p, dst)
                needs_rev = real_dur > target_ms * 1.25
                st_label = 'CACHED' if was_cached else ('WARNING' if needs_rev else 'SUCCESS')
                TD.log_cue_telemetry({
                    'cue_id': c['id'], 'start_ms': c['a'], 'end_ms': c['b'],
                    'model': cfg['model'], 'voice_id': vid, 'chars': len(dub_clean),
                    'target_ms': target_ms, 'actual_ms': real_dur,
                    'infer_ms': infer_ms, 'ffmpeg_ms': ffmpeg_ms, 'retries': retries,
                    'state': st_label, 'error_code': 'DURATION_OVERFLOW' if needs_rev else 'OK',
                    'error_msg': f'Vượt thời lượng ({real_dur}ms > {target_ms}ms)' if needs_rev else '',
                })
                with lock:
                    results[c['id']] = {
                        'cue': c, 'wav': str(dst), 'dur_ms': real_dur, 'voice_id': vid,
                        'gender': gender, 'emotion': emo, 'needs_review': needs_rev,
                        'state': st_label,
                        'note': f'Vượt thời lượng ({real_dur}ms > {target_ms}ms)' if needs_rev else '',
                    }
                    stats['ok'] += 1
                    if was_cached:
                        stats['cached'] += 1
                    if needs_rev:
                        stats['review'] += 1
                    stats['done'] += 1
                    pct = _refresh_timing_and_pct()
                    self._emit(5, pct, f"Giai đoạn 2/3: Đang tạo giọng ({stats['done']}/{total} • {pct:.1f}%)", stats, force=(stats['done'] == total))

            if is_batch_isolated:
                # Single persistent isolated worker for KorvaTTS / Kokoro (loads model ONCE per voice!)
                eng_k = 'korva' if 'Korva' in cfg['provider'] else 'kokoro'
                uncached_jobs = []
                for j in jobs:
                    if not self.cancel_mgr.wait_if_paused():
                        break
                    idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms = j
                    tc_p, tc_dur = TD.get_cached_timed(timed_ck)
                    if tc_p is not None:
                        dst = out_dir / f'{idx:04d}_{c["id"]}.wav'
                        shutil.copyfile(tc_p, dst)
                        needs_rev = tc_dur > target_ms * 1.25
                        with lock:
                            results[c['id']] = {
                                'cue': c, 'wav': str(dst), 'dur_ms': tc_dur, 'voice_id': vid,
                                'gender': gender, 'emotion': emo, 'needs_review': needs_rev, 'state': 'CACHED',
                                'note': f'Vượt thời lượng ({tc_dur}ms > {target_ms}ms)' if needs_rev else '',
                            }
                            stats['ok'] += 1; stats['cached'] += 1; stats['done'] += 1
                            if needs_rev:
                                stats['review'] += 1
                            pct = _refresh_timing_and_pct()
                            self._emit(5, pct, f"Giai đoạn 2/3: Đang tạo giọng ({stats['done']}/{total} • {pct:.1f}%)", stats, force=(stats['done'] == total))
                        continue
                    rc_p, _rc_dur = TD.get_cached_raw(raw_ck)
                    if rc_p is not None:
                        _finalize_cue_from_raw(idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms, rc_p, 0.0, True, 0)
                        continue
                    uncached_jobs.append(j)

                if uncached_jobs and not self.cancel_ev.is_set():
                    with tempfile.TemporaryDirectory() as batch_dir:
                        b_path = Path(batch_dir)
                        w_jobs = [{'id': j[0], 'voice': j[4], 'text': j[2]} for j in uncached_jobs]
                        t_b0 = time.perf_counter()
                        w_errs = channels.generate(
                            eng_k, w_jobs, b_path,
                            log=lambda m: self._emit(5, _refresh_timing_and_pct(), f'Giai đoạn 2/3: {m}', stats),
                            cancel_ev=self.cancel_ev,
                        )
                        avg_inf = ((time.perf_counter() - t_b0) * 1000.0) / max(1, len(uncached_jobs))
                        TD.RAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                        for j in uncached_jobs:
                            if not self.cancel_mgr.wait_if_paused():
                                break
                            idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms = j
                            if str(idx) in w_errs:
                                code, r_msg = TD.classify_tts_error(w_errs[str(idx)])
                                errors.append({'idx': idx, 'cue': c, 'code': code, 'reason': r_msg, 'state': 'FAILED'})
                                TD.log_cue_telemetry({
                                    'cue_id': c['id'], 'start_ms': c['a'], 'end_ms': c['b'],
                                    'model': cfg['model'], 'voice_id': vid, 'chars': len(dub_clean),
                                    'target_ms': target_ms, 'actual_ms': 0, 'infer_ms': avg_inf,
                                    'state': 'FAILED', 'error_code': code, 'error_msg': r_msg,
                                })
                                with lock:
                                    stats['failed'] += 1; stats['done'] += 1
                                    pct = _refresh_timing_and_pct()
                                    self._emit(5, pct, f"Giai đoạn 2/3: Đang tạo giọng ({stats['done']}/{total} • {pct:.1f}%)", stats, force=True)
                                continue
                            raw_src = b_path / f'{idx:04}.wav'
                            raw_dst = TD.RAW_CACHE_DIR / f'{raw_ck}.wav'
                            ok_r, _rd, r_err = TD.validate_wav_integrity(raw_src)
                            if not ok_r:
                                errors.append({'idx': idx, 'cue': c, 'code': r_err, 'reason': 'Âm thanh đầu ra rỗng hoặc lỗi.', 'state': 'FAILED'})
                                with lock:
                                    stats['failed'] += 1; stats['done'] += 1
                                    self._emit(5, _refresh_timing_and_pct(), f"Giai đoạn 2/3: Đang tạo giọng ({stats['done']}/{total})", stats, force=True)
                                continue
                            shutil.copyfile(raw_src, raw_dst)
                            _finalize_cue_from_raw(idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms, raw_dst, avg_inf, False, 0)
            else:
                max_w = self._worker_count()

                def _process_job(job):
                    idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms = job
                    if not self.cancel_mgr.wait_if_paused() or quota_hit.is_set():
                        return
                    with lock:
                        stats['active'] += 1
                    try:
                        tc_p, tc_dur = TD.get_cached_timed(timed_ck)
                        if tc_p is not None:
                            dst = out_dir / f'{idx:04d}_{c["id"]}.wav'
                            shutil.copyfile(tc_p, dst)
                            needs_rev = tc_dur > target_ms * 1.25
                            with lock:
                                results[c['id']] = {
                                    'cue': c, 'wav': str(dst), 'dur_ms': tc_dur, 'voice_id': vid,
                                    'gender': gender, 'emotion': emo, 'needs_review': needs_rev, 'state': 'CACHED',
                                    'note': f'Vượt thời lượng ({tc_dur}ms > {target_ms}ms)' if needs_rev else '',
                                }
                                stats['ok'] += 1; stats['cached'] += 1; stats['done'] += 1
                                if needs_rev:
                                    stats['review'] += 1
                                pct = _refresh_timing_and_pct()
                                self._emit(5, pct, f"Giai đoạn 2/3: Đang tạo giọng ({stats['done']}/{total} • {pct:.1f}%)", stats, force=(stats['done'] == total))
                            return

                        rc_p, _rc_dur = TD.get_cached_raw(raw_ck)
                        if rc_p is not None:
                            _finalize_cue_from_raw(idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms, rc_p, 0.0, True, 0)
                            return

                        # Bounded 2-pass retry ONLY for recoverable errors (§07)
                        last_exc = None
                        retries_used = 0
                        t_inf0 = time.perf_counter()
                        TD.RAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                        raw_target = TD.RAW_CACHE_DIR / f'{raw_ck}.wav'
                        for attempt in range(3):
                            if not self.cancel_mgr.wait_if_paused() or quota_hit.is_set():
                                return
                            retries_used = attempt
                            try:
                                synthesize_one_cue(
                                    self.ui, dub_clean, cfg['provider'], cfg['model'], vid, raw_target,
                                    speed=cfg['speed'], pitch_st=0.0, emotion=emo,
                                    genre=cfg['genre'], target_ms=0, sync_mode='',
                                    scheduler=self.rt.scheduler, cancel_mgr=self.cancel_mgr,
                                )
                                ok_w, _rd, w_err = TD.validate_wav_integrity(raw_target)
                                if not ok_w:
                                    raise RuntimeError(f'{w_err}: Audio đầu ra rỗng hoặc lỗi.')
                                last_exc = None
                                break
                            except Exception as exc:
                                if str(exc) == '__CANCELLED__' or self.cancel_ev.is_set():
                                    return
                                last_exc = exc
                                code, _rm = TD.classify_tts_error(exc)
                                if code == 'RATE_LIMIT':
                                    quota_hit.set()
                                    break
                                if code in TD.NON_RETRYABLE_CODES:
                                    break
                                time.sleep(0.35 * (attempt + 1))
                        if last_exc is not None:
                            raise last_exc
                        infer_ms = (time.perf_counter() - t_inf0) * 1000.0
                        _finalize_cue_from_raw(idx, c, dub_clean, gender, vid, emo, raw_ck, timed_ck, target_ms, raw_target, infer_ms, False, retries_used)
                    except Exception as exc:
                        if str(exc) == '__CANCELLED__' or self.cancel_ev.is_set():
                            return
                        code, r_msg = TD.classify_tts_error(exc)
                        TD.log_cue_telemetry({
                            'cue_id': c['id'], 'start_ms': c['a'], 'end_ms': c['b'],
                            'model': cfg['model'], 'voice_id': vid, 'chars': len(dub_clean),
                            'target_ms': target_ms, 'actual_ms': 0,
                            'state': 'FAILED', 'error_code': code, 'error_msg': r_msg,
                        })
                        with lock:
                            errors.append({'idx': idx, 'cue': c, 'code': code, 'reason': r_msg, 'state': 'FAILED'})
                            stats['failed'] += 1
                            stats['done'] += 1
                            pct = _refresh_timing_and_pct()
                            self._emit(5, pct, f"Giai đoạn 2/3: Đang tạo giọng ({stats['done']}/{total} • {pct:.1f}%)", stats, force=True)
                    finally:
                        with lock:
                            stats['active'] = max(0, stats['active'] - 1)

                with ThreadPoolExecutor(max_workers=max_w, thread_name_prefix='dm_tts_w') as pool:
                    futs = [pool.submit(_process_job, j) for j in jobs]
                    for fut in as_completed(futs):
                        fut.result()

            # Detect overlapping audio segments (§09)
            ordered_res = sorted(results.values(), key=lambda x: x['cue']['a'])
            overlaps = TD.detect_audio_overlaps(ordered_res)
            if overlaps:
                stats['overlaps'] = len(overlaps)

            # Save checkpoint if cancelled or partial failures
            if errors or self.cancel_ev.is_set():
                save_checkpoint({
                    'src_track': cfg['src_track'], 'provider': cfg['provider'], 'model': cfg['model'],
                    'failed_ids': [e['cue']['id'] for e in errors],
                    'completed_ids': list(results.keys()),
                })
            else:
                clear_checkpoint()

            # Step 2.5/3: Preserve Original BGM via cached/streaming stem separation when Mode 01/04 is active (§03–§05)
            sep_res = None
            if results and not self.cancel_ev.is_set():
                mode_code = BSM.normalize_routing_mode(cfg.get('orig_audio_mode', ORIG_AUDIO_MODES[0]))
                src_file = self.ui.m.get('file', '')
                if not self.ui.m.get('audio'):
                    sep_res = BSM.SeparationResult(
                        ok=False, no_audio_stream=True, fallback_mode=BSM.MODE_DUB_ONLY,
                        message='Video gốc không có luồng âm thanh / nhạc nền — chỉ phát giọng lồng tiếng AI.',
                    )
                elif mode_code in (BSM.MODE_KEEP_BGM, BSM.MODE_CUSTOM) and src_file and Path(src_file).is_file():
                    self._emit(7, _refresh_timing_and_pct(), 'Giai đoạn 3/3: Tách & giữ nhạc nền gốc…', stats, force=True)
                    all_wins = [(int(c['a']), int(c['b'])) for c in subtitles(self.ui.m, cfg['src_track'])]
                    mx_snap = self.ui.m.get('audio_mixer') or {}
                    sep_res = BSM.separate_video_stems(
                        src_file, engine='auto',
                        quality_mode=mx_snap.get('sep_quality', BSM.SEP_QUALITY_MODES[0]),
                        speech_windows_ms=all_wins or None,
                        keep_ambience=bool(mx_snap.get('keep_ambience', True)),
                    )

            # Handle clean user cancellation without overwriting Timeline (§11)
            if self.cancel_ev.is_set():
                self.cancel_mgr.terminate_children()
                self.running = False
                self.state = AIR.JobState.READY
                self.rt.finish_job('tts', job_id=self.job_id, state=AIR.JobState.READY)
                if self.on_error:
                    self.ui.q.put(lambda: self.on_error('__CANCELLED__'))
                return

            # Step 3/3: Commit to Timeline on UI thread (single Undo step + stale-session validation!)
            self._emit(8, _refresh_timing_and_pct(), 'Giai đoạn 3/3: Cập nhật Timeline & đồng bộ Player…', stats, force=True)

            def _commit():
                try:
                    ok_sess, sess_msg = AIR.ResultManager.validate_session(self.ui, self.session_token)
                    if not ok_sess:
                        raise RuntimeError(sess_msg)
                    rep = self._commit_to_timeline(results, errors, stats, sep_res=sep_res)
                    self.running = False
                    self.state = AIR.JobState.COMPLETED if not errors else AIR.JobState.PARTIAL_ERROR
                    self.rt.finish_job('tts', job_id=self.job_id, state=self.state)
                    if self.on_done:
                        self.on_done(rep)
                except Exception as exc:
                    self.running = False
                    self.state = AIR.JobState.FAILED
                    self.rt.finish_job('tts', job_id=self.job_id, state=AIR.JobState.FAILED)
                    if self.on_error:
                        self.on_error(str(exc))

            self.ui.q.put(_commit)
        except Exception as exc:
            self.running = False
            msg = str(exc)
            if msg == '__CANCELLED__' or self.cancel_ev.is_set():
                self.cancel_mgr.terminate_children()
                self.state = AIR.JobState.READY
                self.rt.finish_job('tts', job_id=self.job_id, state=AIR.JobState.READY)
                if self.on_error:
                    self.ui.q.put(lambda: self.on_error('__CANCELLED__'))
                return
            self.state = AIR.JobState.FAILED
            self.rt.finish_job('tts', job_id=self.job_id, state=AIR.JobState.FAILED)
            if self.on_error:
                self.ui.q.put(lambda e=msg: self.on_error(e))

    def _commit_to_timeline(self, results: dict, errors: list, stats: dict, sep_res=None) -> dict:
        ui = self.ui
        cfg = self.cfg
        ui.mark()
        # Non-destructive original audio routing (§01–§07): NEVER set V1/A2 clip vol=10 AND mx['orig']=10 (10%*10%=1% bug!)
        vol_orig = max(0, min(200, int(round(cfg.get('vol_orig', 65)))))
        vol_dub = max(0, min(200, int(round(cfg.get('vol_dub', 100)))))
        mode_code = BSM.normalize_routing_mode(cfg.get('orig_audio_mode', ORIG_AUDIO_MODES[0]))

        for vc in ui.m['clips']:
            if vc['k'] in ('V1', 'A2'):
                vc['muted'] = False
                if int(vc.get('vol', 100)) == 10:
                    vc['vol'] = 100

        # Ensure Track A1 is visible (never silently hidden!)
        hidden = ui.m.setdefault('hidden', [])
        if 'A1' in hidden:
            hidden.remove('A1')

        mx = BSM.ensure_mixer_schema(ui.m.setdefault('audio_mixer', {}), has_dub=True)
        user_cust = bool(mx.get('user_customized'))
        if sep_res is not None:
            BSM.attach_stems_to_project(
                ui.m, sep_res, clip,
                desired_mode=mode_code,
                vol_dub=vol_dub,
                preserve_user_custom=user_cust,
            )
            if not user_cust and sep_res.ok and mode_code == BSM.MODE_KEEP_BGM:
                mx['bgm'] = vol_orig if vol_orig > 0 else 65
                mx['bgm_prev_vol'] = mx['bgm']
            if sep_res.ok and sep_res.bgm_wav:
                ui.peaks(sep_res.bgm_wav, redraw=False)
        else:
            if not user_cust:
                mx['dub'] = vol_dub
                mx['dub_prev_vol'] = vol_dub or 100
                BSM.apply_routing_mode(mx, mode_code, preserve_custom_vols=False)
                if mode_code == BSM.MODE_KEEP_ALL_ORIG:
                    orig_pct = vol_orig if (0 < vol_orig <= 50) else 20
                    mx['orig'] = orig_pct
                    mx['orig_prev_vol'] = orig_pct
                mx['ducking'] = True

        # Remove old dubbing clips on A1/A2 matching the newly generated pair IDs (NEVER touch A3/A4/A5 BGM tracks!)
        new_pairs = {(r['cue'].get('pair') or r['cue']['id']) for r in results.values()}
        ui.m['clips'] = [
            x for x in ui.m['clips']
            if not (x['k'] in ('A1', 'A2') and x.get('pair') in new_pairs)
        ]

        merge = bool(cfg.get('merge_track', True))
        ordered_res = sorted(results.values(), key=lambda x: x['cue']['a'])
        written = 0
        peaks_paths = []
        if sep_res is not None and sep_res.ok and sep_res.bgm_wav:
            peaks_paths.append(sep_res.bgm_wav)
        tracks_touched = set()
        for idx_r, r in enumerate(ordered_res):
            c = r['cue']
            pair_id = c.get('pair') or c['id']
            c['pair'] = pair_id
            if merge:
                dest_k = 'A1'
            else:
                dest_k = 'A1' if r['gender'] == 'male' else 'A2'
            tracks_touched.add(dest_k)
            # Clamp end time safely before next cue if non-overlapping subtitles (§08)
            end_ms = c['a'] + max(80, r['dur_ms'])
            if idx_r + 1 < len(ordered_res):
                nxt_a = int(ordered_res[idx_r + 1]['cue']['a'])
                if nxt_a > c['a'] + 120 and end_ms > nxt_a - 30:
                    end_ms = max(c['a'] + 80, nxt_a - 30)
            a_clip = clip(
                dest_k, c['a'], end_ms,
                f"{c.get('role', 'NV1')} • {r['voice_id']}",
                file=r['wav'], vol=100, speed=1.0, offset=0,
                role=c.get('role', 'NV1'), pair=pair_id,
                voice_id=r['voice_id'], model_id=cfg['model'],
                emotion=r['emotion'], gender=r['gender'],
                needs_review=bool(r.get('needs_review', False)),
            )
            ui.m['clips'].append(a_clip)
            peaks_paths.append(r['wav'])
            written += 1

        if sep_res is not None and (sep_res.no_audio_stream or not sep_res.ok):
            if hasattr(ui, 'status'):
                ui.status(sep_res.message)
            if hasattr(ui, 'notify'):
                ui.notify('info' if sep_res.no_audio_stream else 'warn', 'Âm thanh & Nhạc nền', sep_res.message)

        ui.m['dur'] = max([ui.m['dur']] + [x['b'] for x in ui.m['clips']])
        # Preserve active Player playback; only move Playhead if NOT playing and outside dubbed range (§09, §10)
        if ordered_res and not getattr(ui, 'playing', False) and hasattr(ui, 'at'):
            first_a = int(ordered_res[0]['cue']['a'])
            if ui.at < first_a or ui.at >= int(ordered_res[-1]['cue']['b']):
                ui.at = max(0, first_a)
        if hasattr(ui, 'commit_ai_batch'):
            ui.commit_ai_batch(
                tracks_changed=list(tracks_touched or {'A1'}),
                preserve_playhead=True,
                keep_player_running=True,
                refresh_inspector=True,
            )
            if hasattr(ui, 'peaks_async') and peaks_paths:
                ui.peaks_async(peaks_paths, redraw_once=True)
        else:
            if hasattr(ui, 'audio_mixer_engine'):
                try:
                    ui.audio_mixer_engine.invalidate_dub_cache()
                except Exception:
                    pass
            if hasattr(ui, 'audio_mixer_bar') and hasattr(ui.audio_mixer_bar, 'sync_from_project'):
                try:
                    ui.audio_mixer_bar.sync_from_project(ui.m)
                except Exception:
                    pass
            for p_wav in peaks_paths:
                try:
                    ui.peaks(p_wav, redraw=False)
                except TypeError:
                    ui.peaks(p_wav)
            ui.draw()
            ui.inspector()
            ui.refresh(False)
        return {
            'written': written, 'total': stats['total'], 'ok': stats['ok'],
            'cached': stats['cached'], 'failed': stats['failed'], 'review': stats['review'],
            'errors': errors, 'elapsed': round(time.monotonic() - self.t0, 2),
            'model': cfg.get('model', ''),
            'quota_hit': any('429' in e['reason'] or 'quota' in e['reason'].lower() for e in errors),
        }


# ── THEME-SYNCED ADVANCED VOICE STUDIO DIALOG (§01, §22, §23) ────────────────
class AdvancedVoiceStudioDialog(tk.Toplevel):
    """Lồng tiếng phụ đề thủ công — TunVN Advanced Voice Studio."""

    def __init__(self, ui, target_clip=None):
        self.ui = ui
        self.tm = ui.tm
        self.target_clip = target_clip
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title(f'{BM.APP_NAME} — Lồng tiếng phụ đề thủ công')
        self.transient(ui.r)
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)
        if hasattr(ui, 'brand'):
            ui.brand.apply_window_icon(self)

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(720, sw - 40), min(630, sh - 60)
        self.geometry(f'{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}')
        self.minsize(660, 540)

        self.prefs = load_voice_prefs()
        self._rt = AIR.get_runtime(ui)
        self.runner = None
        self.last_report = None
        self.state = 'idle'
        self._adv_open = False
        self._preflight_gen = 0
        self._voice_probe_gen = 0
        self._btn_pause = None

        # State variables — SCOPE ALWAYS DEFAULTS TO 'Toàn bộ phụ đề' (§03)!
        src_tracks = [k for k in ('S2', 'S1', 'T1') if subtitles(ui.m, k)] or ['S2']
        default_trk = target_clip['k'] if (target_clip and target_clip['k'] in src_tracks) else src_tracks[0]
        self.v_track = tk.StringVar(value=default_trk)
        self.v_scope = tk.StringVar(value=TTS_SCOPES[0])
        self.v_from = tk.IntVar(value=1)
        self.v_to = tk.IntVar(value=max(1, len(subtitles(ui.m, default_trk))))
        self.v_provider = tk.StringVar(value=self.prefs['provider'])
        self.v_model = tk.StringVar(value=self.prefs['model'])
        self.v_lang = tk.StringVar(value='Tiếng Việt')
        self.v_search = tk.StringVar(value='')
        self.v_dual = tk.BooleanVar(value=bool(self.prefs['dual_voice']))
        self.v_voice_main = tk.StringVar(value=self.prefs['voice_main'])
        self.v_voice_male = tk.StringVar(value=self.prefs['voice_male'])
        self.v_voice_female = tk.StringVar(value=self.prefs['voice_female'])
        self.v_genre = tk.StringVar(value=self.prefs['genre'])
        self.v_auto_emo = tk.BooleanVar(value=bool(self.prefs['auto_emotion']))
        self.v_emo = tk.StringVar(value=self.prefs['emotion'])
        self.v_emo_int = tk.IntVar(value=int(self.prefs['emotion_intensity']))
        self.v_threads = tk.StringVar(value=str(self.prefs['threads']))
        self.v_speed = tk.DoubleVar(value=float(self.prefs['speed']))
        self.v_pitch = tk.DoubleVar(value=float(self.prefs['pitch']))
        self.v_vol_orig = tk.IntVar(value=int(self.prefs['vol_orig']))
        self.v_vol_dub = tk.IntVar(value=int(self.prefs['vol_dub']))
        self.v_merge = tk.BooleanVar(value=bool(self.prefs['merge_track']))
        self.v_sync_vid = tk.BooleanVar(value=bool(self.prefs['sync_video']))
        self.v_sync_mode = tk.StringVar(value=self.prefs['sync_mode'])
        self.v_orig_mode = tk.StringVar(value=self.prefs['orig_audio_mode'])
        self.v_save_def = tk.BooleanVar(value=bool(self.prefs['save_default']))
        # Advanced toggles (§15)
        self.v_adv_char = tk.BooleanVar(value=True)
        self.v_adv_align = tk.BooleanVar(value=True)
        self.v_adv_missing = tk.BooleanVar(value=True)
        self.v_adv_trim = tk.BooleanVar(value=True)
        self.v_adv_pitch_keep = tk.BooleanVar(value=True)
        self.v_adv_cache = tk.BooleanVar(value=True)
        self.v_adv_norm = tk.BooleanVar(value=True)

        self._build_ui()
        self._on_provider_change()
        self._refresh_preflight()
        self.protocol('WM_DELETE_WINDOW', self._on_close)
        self.bind('<Escape>', lambda _e: self._on_close())

    def on_reopen(self, target_clip=None):
        """Instant Panel Reuse (<15ms): restores dialog without rebuilding widgets or duplicating active TTS jobs (§03)."""
        if target_clip is not None:
            self.target_clip = target_clip
        # Update track combobox counts
        trk_opts = [f"{k} • Tiếng Việt ({len(subtitles(self.ui.m, k))} dòng)" for k in ('S2', 'S1', 'T1')]
        if hasattr(self, '_cb_track') and self._cb_track.winfo_exists():
            self._cb_track['values'] = trk_opts
            cur_k = self.v_track.get()
            self.v_track_disp.set(next((x for x in trk_opts if x.startswith(cur_k)), trk_opts[0]))
        if self.runner and self.runner.running:
            snap = getattr(self.runner, '_last_progress_snap', None) or {}
            if not self.prog_wrap.winfo_ismapped():
                self.prog_wrap.pack(fill='x', pady=(4, 0))
            st_mode = 'paused' if self.runner.is_paused else 'running'
            self._render_buttons(st_mode)
            if snap:
                self._on_progress(snap.get('step', 5), snap.get('pct', 0.0), snap.get('stage', ''), snap.get('stats', {}))
        else:
            self._refresh_preflight()
        self.deiconify()
        self.lift()
        try:
            self.focus_force()
        except Exception:
            pass

    def _on_close(self):
        """Panel Reuse (§03): withdraw instead of destroying so reopening takes <15ms and never kills background TTS."""
        self._preflight_gen += 1
        self._voice_probe_gen += 1
        self.withdraw()
        if self.runner and self.runner.running:
            self.ui.status('Lồng tiếng đang chạy nền — nhấn Lồng tiếng để mở lại')
        try:
            self.ui.r.focus_set()
        except Exception:
            pass

    def _draw_mini_wave(self, parent, color_hex):
        cv = tk.Canvas(parent, width=42, height=22, bg=self.tm.colors['secondary_panel_bg'], highlightthickness=0, bd=0)
        bars = (4, 8, 14, 18, 11, 16, 9, 13, 6, 10, 5)
        for i, bh in enumerate(bars):
            x = 2 + i * 3.6
            y0 = (22 - bh) / 2
            cv.create_line(x, y0, x, y0 + bh, fill=color_hex, width=2, capstyle='round')
        return cv

    def _draw_avatar_badge(self, parent, bg_hex, glyph_txt):
        cv = tk.Canvas(parent, width=26, height=26, bg=self.tm.colors['secondary_panel_bg'], highlightthickness=0, bd=0)
        cv.create_oval(2, 2, 24, 24, fill=bg_hex, outline=self.tm.colors['border_primary'], width=1)
        cv.create_text(13, 13, text=glyph_txt, fill='#FFFFFF', font=('Segoe UI Semibold', -11))
        return cv

    def _build_ui(self):
        p = self.tm.colors
        # Top Title Bar (Logo | Lồng tiếng phụ đề thủ công ... ✕)
        hdr = tk.Frame(self, bg=p['header_bg'], padx=14, pady=9)
        hdr.pack(fill='x')
        tk.Label(hdr, text='DM', bg=p['accent'], fg=p['active_button_text'],
                 font=('Segoe UI Bold', -11), padx=5, pady=1).pack(side='left', padx=(0, 8))
        tk.Label(hdr, text='|  Lồng tiếng phụ đề thủ công', bg=p['header_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(side='left')
        tk.Button(hdr, text='✕', command=self._on_close, bg=p['header_bg'], fg=p['text_secondary'],
                  activebackground=p['hover_bg'], bd=0, padx=6, pady=1, cursor='hand2', font=('Segoe UI', -12)).pack(side='right')
        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')

        # Scrollable single clean card body matching DM Voice Studio reference
        outer = tk.Frame(self, bg=p['modal_bg'])
        outer.pack(fill='both', expand=True)
        cv = tk.Canvas(outer, bg=p['modal_bg'], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(outer, orient='vertical', command=cv.yview)
        cv.configure(yscrollcommand=sb.set)
        sb.pack(side='right', fill='y')
        cv.pack(side='left', fill='both', expand=True)
        wrap = tk.Frame(cv, bg=p['modal_bg'], padx=14, pady=10)
        wid = cv.create_window((0, 0), window=wrap, anchor='nw')
        wrap.bind('<Configure>', lambda _e: cv.configure(scrollregion=cv.bbox('all')))
        cv.bind('<Configure>', lambda e: cv.itemconfigure(wid, width=e.width))
        cv.bind('<MouseWheel>', lambda e: cv.yview_scroll(int(-1 * (e.delta / 120)), 'units'))

        card = tk.Frame(wrap, bg=p['secondary_panel_bg'], padx=14, pady=12,
                        highlightthickness=1, highlightbackground=p['border_secondary'])
        card.pack(fill='x')

        # Card Header: Waveform + NGUỒN PHỤ ĐỀ & GIỌNG LỒNG TIẾNG  |  Status Pill + Quota
        chdr = tk.Frame(card, bg=p['secondary_panel_bg'])
        chdr.pack(fill='x', pady=(0, 9))
        self._draw_mini_wave(chdr, p['accent']).pack(side='left', padx=(0, 6))
        tk.Label(chdr, text='NGUỒN PHỤ ĐỀ & GIỌNG LỒNG TIẾNG', bg=p['secondary_panel_bg'],
                 fg=p['text_primary'], font=('Segoe UI Semibold', -12)).pack(side='left')
        self.prov_status_lbl = tk.Label(chdr, text='● Local • Sẵn sàng', bg=p['card_bg'], fg=p['status_ok'],
                                        font=('Segoe UI Semibold', -10), padx=9, pady=2)
        self.prov_status_lbl.pack(side='right')
        self.quota_lbl = tk.Label(chdr, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'],
                                  font=('Segoe UI', -9), padx=8)
        self.quota_lbl.pack(side='right')

        def mkrow(lbl_txt, pady=4):
            r = tk.Frame(card, bg=p['secondary_panel_bg'])
            r.pack(fill='x', pady=pady)
            tk.Label(r, text=lbl_txt, width=13, anchor='w', bg=p['secondary_panel_bg'],
                     fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left')
            return r

        # Row 1: Track phụ đề | Phạm vi
        r1 = mkrow('Track phụ đề')
        trk_opts = [f"{k} • Tiếng Việt ({len(subtitles(self.ui.m, k))} dòng)" for k in ('S2', 'S1', 'T1')]
        self.v_track_disp = tk.StringVar(value=next((x for x in trk_opts if x.startswith(self.v_track.get())), trk_opts[0]))
        cb_t = ttk.Combobox(r1, textvariable=self.v_track_disp, values=trk_opts, state='readonly', width=26)
        self._cb_track = cb_t
        cb_t.pack(side='left', fill='x', expand=True)
        cb_t.bind('<<ComboboxSelected>>', lambda _e: (self.v_track.set(self.v_track_disp.get().split()[0]), self._refresh_preflight()))
        cb_sc = ttk.Combobox(r1, textvariable=self.v_scope, values=list(TTS_SCOPES), state='readonly', width=24)
        cb_sc.pack(side='left', fill='x', expand=True, padx=(8, 0))
        cb_sc.bind('<<ComboboxSelected>>', lambda _e: self._refresh_preflight())

        # Row 2: Nguồn giọng | Model | Kho Model & CapCut
        r2 = mkrow('Nguồn giọng')
        cb_p = ttk.Combobox(r2, textvariable=self.v_provider, values=list(PROVIDER_CATALOG.keys()), state='readonly', width=24)
        cb_p.pack(side='left', fill='x', expand=True)
        cb_p.bind('<<ComboboxSelected>>', lambda _e: self._on_provider_change())
        tk.Label(r2, text='Model', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left', padx=(10, 6))
        self.cb_model = ttk.Combobox(r2, textvariable=self.v_model, state='readonly', width=18)
        self.cb_model.pack(side='left', fill='x', expand=True)
        tk.Button(r2, text='📦', command=lambda: LTH.open_local_model_manager(self.ui, on_changed=self._on_provider_change),
                  bg=p['card_bg'], fg=p['accent'], bd=0, padx=7, pady=3, cursor='hand2', font=('Segoe UI', -11)).pack(side='left', padx=(6, 0))
        tk.Button(r2, text='🎬', command=lambda: LTH.open_capcut_import_dialog(self.ui),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=7, pady=3, cursor='hand2', font=('Segoe UI', -11)).pack(side='left', padx=(4, 0))

        # Row 3: Ngôn ngữ | Tìm giọng đọc (accent-insensitive!) | Làm mới
        r3 = mkrow('Ngôn ngữ')
        self.cb_lang = ttk.Combobox(r3, textvariable=self.v_lang, values=['Tất cả', 'Tiếng Việt', 'English'], state='readonly', width=18)
        self.cb_lang.pack(side='left')
        self.cb_lang.bind('<<ComboboxSelected>>', lambda _e: self._filter_voices())
        ent_s = tk.Entry(r3, textvariable=self.v_search, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'],
                         bd=0, highlightthickness=1, highlightbackground=p['input_border'], font=('Segoe UI', -10))
        ent_s.pack(side='left', fill='x', expand=True, padx=(8, 4), ipady=4)
        self.v_search.trace_add('write', lambda *_: self._filter_voices())
        tk.Button(r3, text='↻', command=self._refresh_voices_list, bg=p['card_bg'], fg=p['text_primary'],
                  bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -11)).pack(side='left')

        # Row 4: Giọng chính | Thử giọng
        r4 = mkrow('Giọng chính')
        self.cb_v_main = ttk.Combobox(r4, textvariable=self.v_voice_main, state='readonly', width=34)
        self.cb_v_main.pack(side='left', fill='x', expand=True)
        tk.Button(r4, text='🔊 Thử giọng',
                  command=lambda: self._audition_voice(self.v_voice_main.get(), 'Xin chào, đây là giọng lồng tiếng chính của TunVN.'),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(8, 0))

        # Row 5: Checkbox Lồng tiếng 2 giọng Nam / Nữ
        tk.Frame(card, bg=p['divider'], height=1).pack(fill='x', pady=(6, 4))
        self._r_dual_hdr = tk.Frame(card, bg=p['secondary_panel_bg'])
        self._r_dual_hdr.pack(fill='x', pady=2)
        tk.Checkbutton(self._r_dual_hdr, text='Lồng tiếng 2 giọng Nam / Nữ', variable=self.v_dual, command=self._toggle_dual_rows,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['accent'],
                       activebackground=p['secondary_panel_bg'], font=('Segoe UI Semibold', -11)).pack(side='left')
        tk.Button(self._r_dual_hdr, text='⇄ Đảo giọng Nam/Nữ', command=self._swap_voices,
                  bg=p['card_bg'], fg=p['accent'], bd=0, padx=8, pady=2, cursor='hand2', font=('Segoe UI', -9)).pack(side='right')

        # Collapsible Male/Female dual voice rows with Avatar + Waveform + ▶ button
        self.dual_box = tk.Frame(card, bg=p['secondary_panel_bg'])
        self.dual_box.pack(fill='x')

        rm = tk.Frame(self.dual_box, bg=p['secondary_panel_bg']); rm.pack(fill='x', pady=3)
        tk.Label(rm, text='Giọng nam', width=13, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left')
        self._draw_avatar_badge(rm, '#2B5B84', '♂').pack(side='left', padx=(0, 6))
        self.cb_v_male = ttk.Combobox(rm, textvariable=self.v_voice_male, state='readonly', width=28)
        self.cb_v_male.pack(side='left', fill='x', expand=True)
        self._draw_mini_wave(rm, p['accent']).pack(side='left', padx=(6, 4))
        tk.Button(rm, text='▶', command=lambda: self._audition_voice(self.v_voice_male.get(), 'Cuối cùng thì em cũng đến. Anh đã đợi em ở đây từ rất lâu rồi.'),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, width=3, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')

        rf = tk.Frame(self.dual_box, bg=p['secondary_panel_bg']); rf.pack(fill='x', pady=3)
        tk.Label(rf, text='Giọng nữ', width=13, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left')
        self._draw_avatar_badge(rf, '#9D3C6B', '♀').pack(side='left', padx=(0, 6))
        self.cb_v_female = ttk.Combobox(rf, textvariable=self.v_voice_female, state='readonly', width=28)
        self.cb_v_female.pack(side='left', fill='x', expand=True)
        self._draw_mini_wave(rf, p['accent']).pack(side='left', padx=(6, 4))
        tk.Button(rf, text='▶', command=lambda: self._audition_voice(self.v_voice_female.get(), 'Anh nghĩ em sẽ dễ dàng bỏ cuộc như vậy sao? Còn lâu nhé!'),
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, width=3, pady=3, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')

        # Row 8: Phong cách | Theo ngữ cảnh | Cảm xúc
        r8 = mkrow('Phong cách', pady=5)
        ttk.Combobox(r8, textvariable=self.v_genre, values=list(MOVIE_GENRES), state='readonly', width=20).pack(side='left', fill='x', expand=True)
        tk.Checkbutton(r8, text='Theo ngữ cảnh', variable=self.v_auto_emo, bg=p['secondary_panel_bg'],
                       fg=p['text_primary'], selectcolor=p['accent'], activebackground=p['secondary_panel_bg'],
                       font=('Segoe UI', -10)).pack(side='left', padx=(10, 6))
        ttk.Combobox(r8, textvariable=self.v_emo, values=list(EMOTIONS), state='readonly', width=13).pack(side='left')

        # Row 9: 5 Horizontal Controls (Luồng | Tốc độ | Cao độ | Vol gốc | Vol lồng)
        r5 = tk.Frame(card, bg=p['secondary_panel_bg'])
        r5.pack(fill='x', pady=(4, 6))
        for lb, wfn in [
            ('Luồng', lambda par: ttk.Combobox(par, textvariable=self.v_threads, values=list(THREAD_CHOICES), state='readonly', width=7)),
            ('Tốc độ', lambda par: tk.Spinbox(par, from_=0.50, to=2.00, increment=0.05, textvariable=self.v_speed, width=7, bg=p['input_bg'], fg=p['text_primary'], bd=0)),
            ('Cao độ', lambda par: tk.Spinbox(par, from_=-6, to=6, increment=1, textvariable=self.v_pitch, width=6, bg=p['input_bg'], fg=p['text_primary'], bd=0)),
            ('Vol gốc %', lambda par: tk.Spinbox(par, from_=0, to=200, increment=5, textvariable=self.v_vol_orig, width=6, bg=p['input_bg'], fg=p['text_primary'], bd=0)),
            ('Vol lồng %', lambda par: tk.Spinbox(par, from_=0, to=200, increment=5, textvariable=self.v_vol_dub, width=6, bg=p['input_bg'], fg=p['text_primary'], bd=0)),
        ]:
            cell = tk.Frame(r5, bg=p['secondary_panel_bg'])
            cell.pack(side='left', fill='x', expand=True, padx=3)
            tk.Label(cell, text=lb, bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Segoe UI', -10)).pack(anchor='w')
            wfn(cell).pack(anchor='w', fill='x', pady=(2, 0))

        # Row 10: Xử lý âm thanh gốc (4 chế độ §03, §07) | Gộp audio | Đồng bộ video
        r_bgm = mkrow('Âm thanh gốc', pady=4)
        ttk.Combobox(r_bgm, textvariable=self.v_orig_mode, values=list(ORIG_AUDIO_MODES), state='readonly', width=28).pack(side='left', fill='x', expand=True)
        if hasattr(self.ui, 'audio_mixer_bar'):
            tk.Button(
                r_bgm, text='🎛 Audio Mixer', command=self.ui.audio_mixer_bar.open_mixer_dialog,
                bg=p['card_bg'], fg=p['accent'], bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI Semibold', -10),
            ).pack(side='left', padx=(8, 0))

        r10 = tk.Frame(card, bg=p['secondary_panel_bg'])
        r10.pack(fill='x', pady=2)
        tk.Checkbutton(r10, text='Gộp audio thành 1 track', variable=self.v_merge, bg=p['secondary_panel_bg'],
                       fg=p['text_primary'], selectcolor=p['accent'], activebackground=p['secondary_panel_bg'],
                       font=('Segoe UI', -10)).pack(side='left')
        tk.Checkbutton(r10, text='Đồng bộ tốc độ video', variable=self.v_sync_vid, bg=p['secondary_panel_bg'],
                       fg=p['text_primary'], selectcolor=p['accent'], activebackground=p['secondary_panel_bg'],
                       font=('Segoe UI', -10)).pack(side='left', padx=(18, 0))

        # Row 11: Collapsible Cài đặt nâng cao (§15)
        self.adv_btn = tk.Button(card, text='▸  Cài đặt nâng cao', command=self._toggle_adv, anchor='w',
                                 bg=p['card_bg'], fg=p['text_primary'], activebackground=p['hover_bg'],
                                 bd=0, padx=10, pady=6, cursor='hand2', font=('Segoe UI Semibold', -10))
        self.adv_btn.pack(fill='x', pady=(6, 4))
        self.adv_box = tk.Frame(card, bg=p['main_panel_bg'], padx=10, pady=8,
                                highlightthickness=1, highlightbackground=p['border_secondary'])
        adv_grid = tk.Frame(self.adv_box, bg=p['main_panel_bg'])
        adv_grid.pack(fill='x')
        for idx, (var, tx) in enumerate([
            (self.v_adv_char, 'Nhận diện nhân vật'),
            (self.v_adv_align, 'Căn chỉnh thời gian'),
            (self.v_adv_missing, 'Kiểm tra câu bị thiếu'),
            (self.v_adv_trim, 'Loại bỏ khoảng lặng thừa'),
            (self.v_adv_pitch_keep, 'Bảo toàn cao độ'),
            (self.v_adv_cache, 'Sử dụng bộ nhớ đệm'),
            (self.v_adv_norm, 'Chuẩn hóa âm lượng'),
        ]):
            tk.Checkbutton(adv_grid, text=tx, variable=var, bg=p['main_panel_bg'], fg=p['text_primary'],
                           selectcolor=p['input_bg'], activebackground=p['main_panel_bg'], font=('Segoe UI', -10)).grid(
                row=idx // 2, column=idx % 2, sticky='w', padx=(0, 14), pady=1)
        r_sync = tk.Frame(self.adv_box, bg=p['main_panel_bg']); r_sync.pack(fill='x', pady=(6, 0))
        tk.Label(r_sync, text='Chế độ đồng bộ:', bg=p['main_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        ttk.Combobox(r_sync, textvariable=self.v_sync_mode, values=list(SYNC_MODES), state='readonly', width=24).pack(side='left', padx=6)
        ttk.Combobox(r_sync, textvariable=self.v_orig_mode, values=list(ORIG_AUDIO_MODES), state='readonly', width=22).pack(side='left')

        # Row 12: Compact Ready Status + Progress Bar (§18)
        r_st = tk.Frame(card, bg=p['secondary_panel_bg'])
        r_st.pack(fill='x', pady=(4, 2))
        self.preflight_lbl = tk.Label(r_st, text='✓ Sẵn sàng lồng tiếng', bg=p['secondary_panel_bg'],
                                      fg=p['status_ok'], font=('Segoe UI Semibold', -10), anchor='w')
        self.preflight_lbl.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(r_st, text='', bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10))
        self.pct_lbl.pack(side='right')

        self.prog_wrap = tk.Frame(card, bg=p['secondary_panel_bg'])
        self.stage_lbl = tk.Label(self.prog_wrap, text='', bg=p['secondary_panel_bg'], fg=p['text_primary'], font=('Segoe UI', -10), anchor='w')
        self.stage_lbl.pack(fill='x')
        self.pb = ttk.Progressbar(self.prog_wrap, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=3)
        self.stats_lbl = tk.Label(self.prog_wrap, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'], font=('Consolas', -9), anchor='w')
        self.stats_lbl.pack(fill='x')

        # Fixed Footer (§19)
        tk.Frame(self, bg=p['divider'], height=1).pack(fill='x')
        foot = tk.Frame(self, bg=p['modal_bg'], padx=14, pady=10)
        foot.pack(fill='x')
        tk.Checkbutton(foot, text='Lưu cấu hình mặc định', variable=self.v_save_def,
                       bg=p['modal_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['modal_bg'], font=('Segoe UI', -10)).pack(side='left')
        self.btn_bar = tk.Frame(foot, bg=p['modal_bg'])
        self.btn_bar.pack(side='right')
        self._render_buttons('idle')
        self._toggle_dual_rows()

    def _toggle_dual_rows(self):
        if self.v_dual.get():
            if not self.dual_box.winfo_ismapped():
                self.dual_box.pack(fill='x', after=self._r_dual_hdr)
        else:
            self.dual_box.pack_forget()
        self._refresh_preflight()

    def _toggle_adv(self):
        self._adv_open = not self._adv_open
        if self._adv_open:
            self.adv_btn.config(text='▾  Cài đặt nâng cao')
            self.adv_box.pack(fill='x', after=self.adv_btn, pady=(0, 6))
        else:
            self.adv_btn.config(text='▸  Cài đặt nâng cao')
            self.adv_box.pack_forget()

    def _refresh_voices_list(self):
        """Offload disk/PowerShell voice rescan to bounded probe pool so UI never freezes (§06A)."""
        self._voice_probe_gen += 1
        gen = self._voice_probe_gen
        self.prov_status_lbl.config(text='● Đang quét danh sách giọng…', fg=self.tm.colors['accent'])

        def _scan_bg():
            LTH.PIPER_ENGINE.scan_voices(force=True)
            LTH.WIN_TTS_ENGINE.scan_voices(force=True, allow_subprocess=True)
            piper_v = _build_piper_voice_entries()
            win_v = _build_windows_voice_entries(allow_subprocess=False)
            AIR.GLOBAL_CACHE.invalidate('tts_prov_status:')

            def _apply():
                if not self.winfo_exists() or gen != self._voice_probe_gen:
                    return
                PROVIDER_CATALOG['Piper TTS (Local)']['voices'] = piper_v
                PROVIDER_CATALOG['Windows System TTS (Offline)']['voices'] = win_v
                self._on_provider_change()

            self.ui.q.put(_apply)

        self._rt.pool.submit_probe(_scan_bg)

    def _filter_voices(self):
        prov = self.v_provider.get()
        cat = PROVIDER_CATALOG.get(prov, PROVIDER_CATALOG['Microsoft Edge Neural TTS'])
        q = _strip_accents(self.v_search.get().strip())
        lang_sel = self.v_lang.get()
        all_v = cat['voices']
        filtered = []
        for v in all_v:
            if lang_sel.startswith('Tiếng Việt') and not str(v.get('lang', '')).lower().startswith('vi'):
                continue
            if lang_sel.startswith('English') and not str(v.get('lang', '')).lower().startswith('en'):
                continue
            if q:
                hay = _strip_accents(f"{v.get('id', '')} {v.get('name', '')} {v.get('gender', '')} {v.get('style', '')} {prov}")
                if q not in hay:
                    continue
            filtered.append(v['id'])
        if not filtered:
            filtered = [v['id'] for v in all_v]
        for cb_w in (self.cb_v_main, self.cb_v_male, self.cb_v_female):
            cb_w['values'] = filtered

    def _on_provider_change(self):
        prov = self.v_provider.get()
        cat = PROVIDER_CATALOG.get(prov, PROVIDER_CATALOG['Microsoft Edge Neural TTS'])
        ready, st_txt = provider_status(self.ui, prov)
        self.prov_status_lbl.config(
            text=f'● {st_txt}' if ready else f'○ {st_txt}',
            fg=self.tm.colors['status_ok'] if ready else self.tm.colors['status_warn'],
        )
        models = cat['models']
        self.cb_model['values'] = models
        if self.v_model.get() not in models:
            self.v_model.set(models[0])

        total_v = len(cat['voices'])
        vi_v = sum(1 for v in cat['voices'] if str(v.get('lang', '')).lower().startswith('vi'))
        self.cb_lang['values'] = [f'Tất cả ({total_v})', f'Tiếng Việt ({vi_v})', 'English']
        if not self.v_lang.get().startswith(('Tất cả', 'Tiếng Việt', 'English')):
            self.v_lang.set(f'Tiếng Việt ({vi_v})' if vi_v else f'Tất cả ({total_v})')

        v_ids = [v['id'] for v in cat['voices']]
        self._filter_voices()
        def_m = BRAND_PROFILES['DM_MALE_01']['default_map'].get(prov, v_ids[0])
        def_f = BRAND_PROFILES['DM_FEMALE_01']['default_map'].get(prov, v_ids[-1])
        if self.v_voice_main.get() not in v_ids:
            self.v_voice_main.set(def_m)
        if self.v_voice_male.get() not in v_ids:
            self.v_voice_male.set(def_m)
        if self.v_voice_female.get() not in v_ids:
            self.v_voice_female.set(def_f)
        self._refresh_preflight()

    def _swap_voices(self):
        m, f = self.v_voice_male.get(), self.v_voice_female.get()
        self.v_voice_male.set(f)
        self.v_voice_female.set(m)

    def _collect_cfg(self) -> dict:
        return {
            'src_track': self.v_track.get(),
            'scope': self.v_scope.get(),
            'provider': self.v_provider.get(),
            'model': self.v_model.get(),
            'voice_main': self.v_voice_main.get(),
            'dual_voice': bool(self.v_dual.get()),
            'voice_male': self.v_voice_male.get(),
            'voice_female': self.v_voice_female.get(),
            'genre': self.v_genre.get(),
            'auto_emotion': bool(self.v_auto_emo.get()),
            'emotion': self.v_emo.get(),
            'emotion_intensity': int(self.v_emo_int.get()),
            'threads': self.v_threads.get(),
            'speed': float(self.v_speed.get()),
            'pitch': float(self.v_pitch.get()),
            'vol_orig': int(self.v_vol_orig.get()),
            'vol_dub': int(self.v_vol_dub.get()),
            'merge_track': bool(self.v_merge.get()),
            'sync_video': bool(self.v_sync_vid.get()),
            'sync_mode': self.v_sync_mode.get(),
            'orig_audio_mode': self.v_orig_mode.get(),
        }

    def _refresh_preflight(self):
        cfg = self._collect_cfg()
        failed_ids = [e['cue']['id'] for e in (self.last_report or {}).get('errors', [])]
        cues = resolve_tts_scope(self.ui, cfg['src_track'], cfg['scope'], self.v_from.get(), self.v_to.get(), failed_ids=failed_ids)
        cat = PROVIDER_CATALOG.get(cfg['provider'], {})
        quota_unit = cat.get('quota_unit', 'Chưa xác định hạn mức')

        def _apply_pf(pf):
            if not self.winfo_exists():
                return
            self.preflight_lbl.config(
                text=f"✓ {pf['valid']}/{pf['total']} câu sẵn sàng lồng tiếng  •  Cache: {pf['cached']}  •  Tạo mới: {pf['to_generate']}"
                if pf['total'] > 0 else 'Chưa có phụ đề. Vui lòng bóc tách hoặc nhập phụ đề.'
            )
            self.quota_lbl.config(text=f"Cần: {pf['new_chars']:,} ký tự  •  {quota_unit}")

        # Small tracks (<250 cues) compute synchronously in <5ms; large tracks offload to bounded probe pool
        if len(cues) <= 250:
            _apply_pf(preflight_summary(self.ui, cues, cfg))
            return
        self._preflight_gen += 1
        gen = self._preflight_gen
        cues_snap = [dict(c) for c in cues]
        self.preflight_lbl.config(text=f'Đang tính thống kê cho {len(cues_snap)} câu…')

        def _bg():
            pf = preflight_summary(self.ui, cues_snap, cfg)
            self.ui.q.put(lambda r=pf, g=gen: _apply_pf(r) if (self.winfo_exists() and g == self._preflight_gen) else None)

        self._rt.pool.submit_probe(_bg)

    def _audition_voice(self, voice_id: str, sample_text: str):
        """Instant single-voice audition without running full dubbing (§11)."""
        cfg = self._collect_cfg()
        ready, st = provider_status(self.ui, cfg['provider'])
        if not ready:
            mb.showwarning('Nghe thử giọng', f'Nguồn giọng chưa sẵn sàng: {st}', parent=self)
            return
        self.stage_lbl.config(text=f'🔊 Đang tạo bản nghe thử ({voice_id})…')

        def work():
            try:
                if winsound is not None:
                    winsound.PlaySound(None, winsound.SND_PURGE)
                ck = build_tts_cache_key(sample_text, cfg['provider'], cfg['model'], voice_id, 'AUDIT', cfg['speed'], cfg['pitch'], cfg['emotion'], cfg['genre'])
                cp, _d = get_cached_wav(ck)
                if cp is None:
                    TTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
                    cp = TTS_CACHE_DIR / f'{ck}.wav'
                    synthesize_one_cue(self.ui, sample_text, cfg['provider'], cfg['model'], voice_id, cp, speed=cfg['speed'], pitch_st=cfg['pitch'], emotion=cfg['emotion'], genre=cfg['genre'])
                if winsound is not None:
                    winsound.PlaySound(str(cp), winsound.SND_FILENAME | winsound.SND_ASYNC)
                return True, f'🔊 Đang phát nghe thử: {voice_id}'
            except Exception as exc:
                return False, str(exc)

        def done(out):
            if not self.winfo_exists():
                return
            ok, msg = out
            self.stage_lbl.config(text=msg if ok else f'Lỗi nghe thử: {msg[:120]}')

        threading.Thread(target=lambda: self.ui.q.put(lambda r=work(): done(r)), daemon=True).start()

    def _toggle_pause_dubbing(self):
        if not (self.runner and self.runner.running):
            return
        paused = self.runner.toggle_pause()
        self._render_buttons('paused' if paused else 'running')
        if paused:
            self.stage_lbl.config(text='⏸ Đang tạm dừng tạo giọng — bấm Tiếp tục để chạy tiếp.')
        else:
            self.stage_lbl.config(text='▶ Đang tiếp tục tạo giọng…')

    def _render_buttons(self, st: str):
        self.state = st
        self._btn_pause = None
        p = self.tm.colors
        for w in self.btn_bar.winfo_children():
            w.destroy()

        def mk(tx, fn, acc=False, dng=False):
            bg = p['status_err'] if dng else (p['accent'] if acc else p['card_bg'])
            fg = '#FFFFFF' if dng else (p['active_button_text'] if acc else p['text_primary'])
            b = tk.Button(self.btn_bar, text=tx, command=fn, bg=bg, fg=fg, bd=0, padx=12, pady=5,
                          cursor='hand2', font=('Segoe UI Semibold', -10))
            b.pack(side='left', padx=(6, 0))
            return b

        if st == 'idle':
            mk('Quản lý model', self.open_tts_model_manager)
            mk('Đóng', self._on_close)
            mk('Bắt đầu lồng tiếng', self.start_dubbing, acc=True)
        elif st in ('running', 'paused'):
            mk('Thu nhỏ', self._on_close)
            is_p = (st == 'paused') or bool(self.runner and self.runner.is_paused)
            self._btn_pause = mk('▶ Tiếp tục' if is_p else '⏸ Tạm dừng', self._toggle_pause_dubbing)
            mk('Hủy', lambda: self.runner.cancel() if self.runner else None, dng=True)
        else:
            if self.last_report and self.last_report.get('errors'):
                mk('Xem & sửa câu lỗi', self.open_failed_cues_dialog)
                mk('Tạo lại câu lỗi', lambda: self.start_dubbing(only_failed=True))
            mk('Quản lý model', self.open_tts_model_manager)
            mk('Đóng', self._on_close, acc=True)

    def open_tts_model_manager(self):
        """In-app Offline TTS Model Manager (§03): Install / Check / Test / Refresh / Uninstall without CMD."""
        p = self.tm.colors
        win = tk.Toplevel(self, bg=p['modal_bg'])
        win.title(f'{BM.APP_NAME} — Quản lý Model Lồng tiếng Offline')
        win.geometry('660x440')
        win.transient(self)
        tk.Label(win, text='QUẢN LÝ MODEL TTS OFFLINE (LOCAL)', bg=p['modal_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -13)).pack(anchor='w', padx=14, pady=(12, 4))
        log_lbl = tk.Label(win, text='Chọn model để tải, kiểm tra, nghe thử hoặc gỡ cài đặt.',
                           bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10))
        log_lbl.pack(anchor='w', padx=14, pady=(0, 8))
        rows_box = tk.Frame(win, bg=p['modal_bg'])
        rows_box.pack(fill='both', expand=True, padx=14, pady=4)

        def _refresh_rows():
            for w in rows_box.winfo_children():
                w.destroy()
            entries = [
                ('vieneu', 'VieNeu-TTS v3 Turbo (48 kHz ONNX)', LTH.VIENEU_ENGINE.is_available(), f'ONNX ({LTH.VIENEU_ENGINE._device_used})'),
                ('korva', 'KorvaTTS (Hoàng Nam / Khánh Vy)', channels.is_installed('korva'), f"{channels.env_size_mb('korva')} MB"),
                ('kokoro', 'Kokoro Vietnamese (Local CPU)', channels.is_installed('kokoro'), f"{channels.env_size_mb('kokoro')} MB"),
                ('piper', 'Piper TTS (Siêu nhẹ CPU)', LTH.PIPER_ENGINE.is_available() or channels.is_installed('piper'), f"{channels.env_size_mb('piper')} MB"),
            ]
            for bk, title, ready, info in entries:
                card = tk.Frame(rows_box, bg=p['card_bg'], highlightbackground=p['border_primary'], highlightthickness=1)
                card.pack(fill='x', pady=4)
                st_txt = '● Sẵn sàng' if ready else '○ Chưa cài đặt'
                st_col = p['status_ok'] if ready else p['text_muted']
                left = tk.Frame(card, bg=p['card_bg'])
                left.pack(side='left', fill='x', expand=True, padx=10, pady=8)
                tk.Label(left, text=title, bg=p['card_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -11)).pack(anchor='w')
                tk.Label(left, text=f'{st_txt}  •  {info}', bg=p['card_bg'], fg=st_col, font=('Segoe UI', -9)).pack(anchor='w')
                btns = tk.Frame(card, bg=p['card_bg'])
                btns.pack(side='right', padx=8)

                def _do_install(k=bk, nm=title):
                    log_lbl.config(text=f'Đang tải & cài đặt {nm} (không cần CMD)…')
                    def _w():
                        try:
                            channels.install(k, on_log=lambda m: self.ui.q.put(lambda s=m: log_lbl.config(text=s) if win.winfo_exists() else None))
                            self.ui.q.put(lambda: (log_lbl.config(text=f'✓ Đã cài xong {nm}!'), _refresh_rows(), self._on_provider_change()) if win.winfo_exists() else None)
                        except Exception as exc:
                            self.ui.q.put(lambda e=str(exc): log_lbl.config(text=f'✖ Lỗi cài {nm}: {e[:120]}') if win.winfo_exists() else None)
                    threading.Thread(target=_w, daemon=True).start()

                def _do_remove(k=bk, nm=title):
                    if mb.askyesno('Gỡ model', f'Gỡ môi trường {nm}?', parent=win):
                        channels.uninstall(k)
                        log_lbl.config(text=f'Đã gỡ {nm}.')
                        _refresh_rows()
                        self._on_provider_change()

                if not ready:
                    tk.Button(btns, text='Tải model', command=_do_install, bg=p['accent'], fg=p['active_button_text'],
                              bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='left', padx=3)
                else:
                    tk.Button(btns, text='Thử giọng', command=lambda k=bk: self._audition_voice(channels.VOICES[k][0], 'Xin chào, đây là bản thử giọng tiếng Việt của TunVN.'),
                              bg=p['input_bg'], fg=p['text_primary'], bd=0, padx=8, pady=4, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=3)
                    if bk in ('korva', 'kokoro', 'piper'):
                        tk.Button(btns, text='Gỡ model', command=_do_remove, bg=p['input_bg'], fg=p['status_err'],
                                  bd=0, padx=8, pady=4, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=3)

        _refresh_rows()
        foot = tk.Frame(win, bg=p['modal_bg'])
        foot.pack(fill='x', padx=14, pady=10)
        tk.Button(foot, text='Làm mới', command=_refresh_rows, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='left')
        tk.Button(foot, text='Đóng', command=win.destroy, bg=p['accent'], fg=p['active_button_text'], bd=0, padx=14, pady=5, cursor='hand2').pack(side='right')

    def open_failed_cues_dialog(self):
        """Manual review & retry dialog for failed TTS cues (§07)."""
        errs = (self.last_report or {}).get('errors', [])
        if not errs:
            return
        p = self.tm.colors
        win = tk.Toplevel(self, bg=p['modal_bg'])
        win.title(f'{BM.APP_NAME} — Danh sách câu lỗi ({len(errs)} câu)')
        win.geometry('740x420')
        win.transient(self)
        lb = tk.Listbox(win, bg=p['input_bg'], fg=p['text_primary'], selectbackground=p['accent'], font=('Segoe UI', -10))
        lb.pack(fill='both', expand=True, padx=12, pady=(10, 6))
        for e in errs:
            c = e['cue']
            lb.insert('end', f"#{e['idx']} [{e.get('code', 'ERROR')}] {c.get('text', '')[:50]}  —  {e.get('reason', '')[:90]}")
        ed_row = tk.Frame(win, bg=p['modal_bg'])
        ed_row.pack(fill='x', padx=12, pady=4)
        v_edit = tk.StringVar()
        tk.Label(ed_row, text='Sửa lời đọc:', bg=p['modal_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left')
        ent = tk.Entry(ed_row, textvariable=v_edit, bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['accent'], bd=0, font=('Segoe UI', -10))
        ent.pack(side='left', fill='x', expand=True, padx=8, ipady=4)

        def _on_sel(_ev=None):
            sel = lb.curselection()
            if sel:
                v_edit.set(errs[sel[0]]['cue'].get('dub') or errs[sel[0]]['cue'].get('text', ''))

        def _save_edit():
            sel = lb.curselection()
            if not sel:
                return
            c = errs[sel[0]]['cue']
            c['dub'] = v_edit.get().strip()
            self.stage_lbl.config(text=f'Đã cập nhật lời đọc riêng cho câu #{errs[sel[0]]["idx"]} (không ghi đè phụ đề hiển thị).')

        lb.bind('<<ListboxSelect>>', _on_sel)
        foot = tk.Frame(win, bg=p['modal_bg'])
        foot.pack(fill='x', padx=12, pady=10)
        tk.Button(foot, text='Lưu lời đọc', command=_save_edit, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=10, pady=5, cursor='hand2').pack(side='left', padx=4)
        tk.Button(foot, text='Tạo lại câu lỗi', command=lambda: (win.destroy(), self.start_dubbing(only_failed=True)),
                  bg=p['accent'], fg=p['active_button_text'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='left', padx=4)
        tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=12, pady=5, cursor='hand2').pack(side='right')

    def start_dubbing(self, only_failed=False):
        if (self.runner and self.runner.running) or self._rt.is_running('tts'):
            return
        cfg = self._collect_cfg()
        if self.v_save_def.get():
            save_voice_prefs({**cfg, 'save_default': True})
        failed_ids = [e['cue']['id'] for e in (self.last_report or {}).get('errors', [])]
        scope = 'Chỉ chạy lại câu lỗi' if only_failed else cfg['scope']
        cues = resolve_tts_scope(self.ui, cfg['src_track'], scope, self.v_from.get(), self.v_to.get(), failed_ids=failed_ids)
        if not cues:
            mb.showwarning(BM.APP_NAME, 'Không có câu phụ đề nào trong phạm vi lồng tiếng.', parent=self)
            return
        if not self.prog_wrap.winfo_ismapped():
            self.prog_wrap.pack(fill='x', pady=(4, 0))
        self.pb['value'] = 0; self.pct_lbl.config(text='0%')
        self._render_buttons('running')
        self.runner = VoiceStudioRunner(
            self.ui, cfg, cues,
            on_progress=self._on_progress, on_done=self._on_done, on_error=self._on_error,
        )
        self.runner.start()

    def _on_progress(self, _step, pct, stage_text, stats):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct
        self.pct_lbl.config(text=f'{pct:.1f}%')
        self.stage_lbl.config(text=stage_text)
        eta_s = f" • Còn ~{stats.get('eta', 0.0):.0f}s" if stats.get('eta', 0.0) > 0.5 else ''
        self.stats_lbl.config(
            text=(
                f"Tổng: {stats['total']} • Đã xử lý: {stats['done']} • Thành công: {stats['ok']} • "
                f"Cache: {stats['cached']} • Đang chạy: {stats.get('active', 0)} • Chờ: {stats.get('pending', 0)} • "
                f"Cần kiểm tra: {stats['review']} • Lỗi: {stats['failed']} • {stats['elapsed']:.1f}s{eta_s}"
            )
        )

    def _on_done(self, rep: dict):
        self.last_report = rep
        if not self.winfo_exists():
            return
        final_pct = round(100.0 * rep['written'] / max(1, rep['total']), 1) if rep['failed'] > 0 else 100.0
        self.pb['value'] = final_pct
        self.pct_lbl.config(text=f'{final_pct:.1f}%')
        if rep['failed'] > 0:
            self.stage_lbl.config(
                text=f"⚠ Dừng với {rep['failed']} câu lỗi: {rep['written']}/{rep['total']} thành công ({rep['cached']} cache) — bấm 'Xem & sửa câu lỗi' hoặc 'Tạo lại câu lỗi'."
            )
        else:
            self.stage_lbl.config(text=f"✓ Hoàn tất lồng tiếng {rep['written']}/{rep['total']} câu ({rep['cached']} từ cache) trong {rep['elapsed']}s!")
        self._render_buttons('done')
        self._refresh_preflight()
        if hasattr(self.ui, 'ai_recovery') and self.ui.ai_recovery is not None:
            try:
                self.ui.ai_recovery.audit_after_task(
                    'tts', total_items=int(rep.get('total', 0)),
                    model=str(rep.get('model', '')), elapsed_s=float(rep.get('elapsed', 0.0)), track_id='A1',
                )
            except Exception:
                pass

    def _on_error(self, msg: str):
        if not self.winfo_exists():
            return
        if msg == '__CANCELLED__':
            self.stage_lbl.config(text='■ Đã hủy tác vụ lồng tiếng theo yêu cầu.')
            self._render_buttons('idle')
            return
        self.stage_lbl.config(text=f'✖ Lỗi: {msg[:150]}')
        self._render_buttons('idle')
        mb.showerror(f'{BM.APP_NAME} — Lồng tiếng', msg, parent=self)


def open_voice_studio(ui, target_clip=None):
    """Singleton Panel Reuse opener (<15ms reopen, zero duplicate TTS jobs while running in background §03)."""
    existing = getattr(ui, 'voice_win', None)
    if existing is not None:
        try:
            if existing.winfo_exists():
                existing.on_reopen(target_clip=target_clip)
                return existing
        except Exception:
            pass
    win = AdvancedVoiceStudioDialog(ui, target_clip=target_clip)
    try:
        ui.voice_win = win
    except Exception:
        pass
    return win
