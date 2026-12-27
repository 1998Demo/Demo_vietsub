"""DM Tun VN • Vietnamese TTS Pronunciation Normalizer (§17).
Normalizes ONLY the spoken TTS text (never modifies displayed subtitle text!):
- Strips JSON leaks, cue IDs, timestamps, ASS override tags, HTML tags, hex colors, markdown.
- Converts Vietnamese numbers accurately by context: phone numbers, years, currency, decimals,
  units (km, kg, %, °C, USD, VND, ...), and integers."""
import re

_DIGITS = ('không', 'một', 'hai', 'ba', 'bốn', 'năm', 'sáu', 'bảy', 'tám', 'chín')

_RE_ASS_TAG = re.compile(r'\{[^}]{1,80}\}')
_RE_HTML_TAG = re.compile(r'<[^>]{1,60}>')
_RE_HEX_COLOR = re.compile(r'#[0-9A-Fa-f]{6}\b')
_RE_BRACKET_TAG = re.compile(r'\[[^\]]{1,40}\]')
_RE_SPK_PFX = re.compile(r'^\s*(?:NV\d+|Nam|Nữ|Speaker\s*\d+|Nhân vật\s*\d+)\s*[:：\-]\s*', re.I)

_UNIT_MAP = {
    'km/h': 'ki-lô-mét trên giờ',
    'km': 'ki-lô-mét',
    'cm': 'xăng-ti-mét',
    'mm': 'mi-li-mét',
    'kg': 'ki-lô-gam',
    'mg': 'mi-li-gam',
    'ml': 'mi-li-lít',
    '°c': 'độ xê',
    '°f': 'độ ép',
    '%': 'phần trăm',
    'usd': 'đô la Mỹ',
    'vnd': 'đồng',
    'vnđ': 'đồng',
    'đ': 'đồng',
    'gb': 'gi-ga-bai',
    'mb': 'mê-ga-bai',
    'tb': 'tê-ra-bai',
    'fps': 'khung hình trên giây',
}


def _read_two(n: int) -> str:
    t, u = divmod(n, 10)
    if t == 0:
        return _DIGITS[u]
    if t == 1:
        if u == 0:
            return 'mười'
        if u == 5:
            return 'mười lăm'
        return f'mười {_DIGITS[u]}'
    base = f'{_DIGITS[t]} mươi'
    if u == 0:
        return base
    if u == 1:
        return f'{base} mốt'
    if u == 4:
        return f'{base} tư'
    if u == 5:
        return f'{base} lăm'
    return f'{base} {_DIGITS[u]}'


def _read_three(n: int, force_hundred=False) -> str:
    h, rem = divmod(n, 100)
    parts = []
    if h > 0 or force_hundred:
        parts.append(f'{_DIGITS[h]} trăm')
        if 0 < rem < 10:
            parts.append('lẻ')
    if rem > 0:
        parts.append(_read_two(rem))
    elif not parts:
        return 'không'
    return ' '.join(parts)


def int_to_vi(n: int) -> str:
    """Convert an integer (up to trillions) into natural Vietnamese spoken words."""
    if n < 0:
        return f'âm {int_to_vi(-n)}'
    if n == 0:
        return 'không'
    scales = ['', 'nghìn', 'triệu', 'tỷ', 'nghìn tỷ']
    groups = []
    v = n
    while v > 0:
        groups.append(v % 1000)
        v //= 1000
    out = []
    for idx in range(len(groups) - 1, -1, -1):
        g = groups[idx]
        if g == 0:
            continue
        force_h = (idx < len(groups) - 1) and (g < 100)
        chunk = _read_three(g, force_hundred=force_h)
        sc = scales[idx] if idx < len(scales) else ''
        out.append(f'{chunk} {sc}'.strip())
    return ' '.join(out)


def _read_digits(s: str) -> str:
    return ' '.join(_DIGITS[int(ch)] for ch in s if ch.isdigit())


def normalize_vn_tts_text(raw_text: str) -> str:
    """Normalize Vietnamese text for natural TTS pronunciation without altering subtitle text (§17)."""
    t = str(raw_text or '').strip()
    if not t:
        return ''
    # 1. Strip technical tags (ASS, HTML, hex colors, bracket tags, speaker prefixes, markdown)
    t = _RE_ASS_TAG.sub(' ', t)
    t = _RE_HTML_TAG.sub(' ', t)
    t = _RE_HEX_COLOR.sub(' ', t)
    t = _RE_BRACKET_TAG.sub(' ', t)
    t = _RE_SPK_PFX.sub('', t)
    t = re.sub(r'[`*_#<>|]+', ' ', t)

    # 2. Phone numbers (e.g. 0912345678 or 0912-345-678) -> read digit by digit
    def _phone_repl(m):
        digits = re.sub(r'\D', '', m.group(0))
        return _read_digits(digits)
    t = re.sub(r'\b0\d{2,3}[\s.\-]?\d{3}[\s.\-]?\d{3,4}\b', _phone_repl, t)

    # 3. Dates (dd/mm/yyyy or dd/mm)
    def _date_repl(m):
        d, mo = int(m.group(1)), int(m.group(2))
        yr = m.group(3)
        if yr:
            return f'ngày {int_to_vi(d)} tháng {int_to_vi(mo)} năm {int_to_vi(int(yr))}'
        return f'ngày {int_to_vi(d)} tháng {int_to_vi(mo)}'
    t = re.sub(r'\b([0-3]?\d)/([01]?\d)(?:/(\d{4}))?\b', _date_repl, t)

    # 4. Decimals with comma or dot (e.g. 3,5 tỷ -> ba phẩy năm tỷ)
    def _dec_repl(m):
        a, b = int(m.group(1)), m.group(2)
        b_words = int_to_vi(int(b)) if len(b) <= 2 else _read_digits(b)
        return f'{int_to_vi(a)} phẩy {b_words}'
    t = re.sub(r'\b(\d{1,6})[,.](\d{1,3})\b(?!\d)', _dec_repl, t)

    # 5. Numbers with units (e.g. 25 km, 50%, 100 USD, 500.000đ)
    unit_pat = '|'.join(re.escape(k) for k in sorted(_UNIT_MAP.keys(), key=len, reverse=True))
    def _unit_repl(m):
        num_s = re.sub(r'[.,]', '', m.group(1))
        u_raw = m.group(2).lower()
        return f'{int_to_vi(int(num_s))} {_UNIT_MAP.get(u_raw, u_raw)}'
    t = re.sub(rf'\b(\d{{1,3}}(?:[.,]\d{{3}})+|\d{{1,9}})\s*({unit_pat})(?=\s|$|[.,!?;:])', _unit_repl, t, flags=re.I)

    # 6. Thousands-separated integers (e.g. 10.000 -> mười nghìn)
    t = re.sub(r'\b(\d{1,3}(?:\.\d{3})+)\b', lambda m: int_to_vi(int(m.group(1).replace('.', ''))), t)

    # 7. Remaining standalone integers (years like 1998, quantities like 10 triệu)
    t = re.sub(r'\b(\d{1,12})\b', lambda m: int_to_vi(int(m.group(1))), t)

    # 8. Clean whitespace & repeated punctuation
    t = re.sub(r'\s+', ' ', t).strip()
    t = re.sub(r'\s+([,.;:!?])', r'\1', t)
    return t
