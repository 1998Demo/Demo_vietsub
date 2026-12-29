"""TunVN • Smart One Line Subtitle Engine (Dịch phụ đề một dòng thông minh).

Provides:
  - DEFAULT_ONE_LINE_CONFIG (§01) mapped directly to runtime translation, validation, preview & export
  - SMART_ONE_LINE_SYSTEM_PROMPT (§05) & CONDENSE_ONE_LINE_PROMPT (§07)
  - Real aspect-ratio + time-based character budget (9:16, 16:9, 1:1) using Unicode NFC codepoints (§02)
  - Real pixel-width measurement via PIL FreeType at output resolution including stroke & shadow (§02, §07, §08)
  - Meaning-preservation verifier (negation, numbers, glossary names, question intent) (§04, §07 Step 4)
  - Automatic 2-attempt local-LLM single-line condenser + <=10% auto-shrink fallback (§07)
  - Track-wide atomic applicator for 4 scopes (§10).
"""
from __future__ import annotations

import json
import math
import re
import unicodedata
from typing import Any, Optional

from PIL import Image, ImageDraw

import font_manager as FM

# ── §01 DEFAULT CONFIGURATION ────────────────────────────────────────────────
DEFAULT_ONE_LINE_CONFIG = {
    'single_line_enabled': True,
    'max_lines': 1,
    'auto_condense': True,
    'preserve_meaning': True,
    'preserve_names': True,
    'preserve_numbers': True,
    'preserve_negation': True,
    'preserve_context': True,
    'preserve_speaker': True,
    'auto_line_break': False,
    'auto_retry_long_text': True,
    'auto_shrink_font': True,
    'max_shrink_pct': 10,
    'target_cps': 17,
    'warning_cps': 19,
    'context_before': 5,
    'context_after': 5,
    'temperature': 0.2,
    'max_rewrite_attempts': 2,
    'apply_scope': 'Toàn bộ Track',
}

APPLY_SCOPES = (
    'Toàn bộ Track',
    'Các câu đang chọn',
    'Từ câu hiện tại đến cuối Track',
    'Câu hiện tại',
)

# ── §05 DEFAULT CINEMATIC ONE-LINE SYSTEM PROMPT ─────────────────────────────
SMART_ONE_LINE_SYSTEM_PROMPT = """Bạn là biên dịch viên phụ đề điện ảnh chuyên nghiệp, chuyên dịch phim Trung Quốc sang tiếng Việt.
Nhiệm vụ của bạn là tạo phụ đề tiếng Việt tự nhiên, ngắn gọn, chính xác và phù hợp với thời gian thoại.

QUY TẮC BẮT BUỘC:
1. Mỗi câu nguồn chỉ trả về một dòng phụ đề dịch.
2. Không sử dụng ký tự xuống dòng trong nội dung.
3. Giữ nguyên ý nghĩa quan trọng của câu nguồn.
4. Ưu tiên cách nói ngắn gọn như người Việt giao tiếp.
5. Giữ đúng tên riêng, số lượng, thời gian và phủ định.
6. Đồng bộ xưng hô theo quan hệ giữa các nhân vật.
7. Dùng ngữ cảnh để hiểu nghĩa, không dịch lại ngữ cảnh.
8. Không gộp lời thoại của nhiều nhân vật.
9. Không đưa nội dung câu tiếp theo vào câu hiện tại.
10. Không tự thêm lời giải thích hoặc ghi chú.
11. Không bỏ qua câu cảm thán hoặc câu trả lời ngắn.
12. Không thêm nội dung không có trong nguyên tác.
13. Không dịch dài hơn mức cần thiết.
14. Ưu tiên phù hợp thời lượng và ngân sách ký tự được cấp.
15. Nếu không thể rút ngắn mà vẫn giữ đúng nghĩa, hãy giữ nguyên ý nghĩa và đánh dấu cần kiểm tra.
16. Không được cắt ngang từ hoặc sử dụng dấu ba chấm để che giấu phần nội dung bị thiếu.
17. Giữ nguyên mã định danh của từng câu.
18. Chỉ trả về dữ liệu đúng cấu trúc JSON được yêu cầu.

Không viết hoa chữ cái đầu của tất cả các từ (không dùng Title Case). Không thêm dấu ngoặc kép thừa, không thêm tên người nói vào nội dung phụ đề."""

# ── §07 STEP 3 CONDENSE PROMPT ───────────────────────────────────────────────
CONDENSE_ONE_LINE_PROMPT = (
    'Hãy rút gọn câu dịch tiếng Việt sau thành một dòng.\n'
    'Giữ nguyên ý nghĩa câu gốc, chủ thể quan trọng, tên riêng, số lượng, phủ định và hành động chính.\n'
    'Loại bỏ từ dư thừa và cách diễn đạt dài dòng.\n'
    'Ưu tiên hội thoại tự nhiên.\n'
    'Không thêm thông tin.\n'
    'Không cắt chữ.\n'
    'Chỉ trả về câu dịch đã tối ưu dạng một dòng duy nhất (không giải thích, không dấu ngoặc kép thừa).'
)

_ASS_BREAK_RE = re.compile(r'\\[Nn]')
_CJK_RE = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
_SRC_NEG_RE = re.compile(r'(没|没有|不|不是|别|不要|不用|无|非|未|莫|\bno\b|\bnot\b|\bnever\b|\bdon\'t\b|\bcan\'t\b)', re.I)
_VI_NEG_RE = re.compile(
    r'(?i)\b(không|ko|chẳng|chả|chưa|đừng|chớ|hết|mất|đâu|nào|khỏi|miễn|vô|bất|thiếu|sai|nhầm|dừng|thôi|nữa)\b'
)
_ARABIC_NUM_RE = re.compile(r'\d+(?:[.,]\d+)?')
_ZH_NUM_MAP = {
    '一': ('1', 'một', 'cả'),
    '两': ('2', 'hai', 'đôi'),
    '二': ('2', 'hai', 'nhị'),
    '三': ('3', 'ba'),
    '四': ('4', 'bốn', 'tư'),
    '五': ('5', 'năm', 'lăm'),
    '六': ('6', 'sáu'),
    '七': ('7', 'bảy'),
    '八': ('8', 'tám'),
    '九': ('9', 'chín'),
    '十': ('10', 'mười', 'chục'),
}
_ZH_QTY_RE = re.compile(r'([一两二三四五六七八九十])[个辆只条张把件次天年月小时分钟块元万千百]')


def normalize_nfc(text: str) -> str:
    """Normalize Vietnamese text to Unicode NFC (§02)."""
    return unicodedata.normalize('NFC', str(text or ''))


def unicode_char_count(text: str) -> int:
    """Exact Unicode display character count (NFC normalized, NOT UTF-8 bytes) (§02)."""
    return len(normalize_nfc(text).strip())


def sanitize_single_line_text(text: str) -> str:
    """Convert any multi-line subtitle (CR/LF/CRLF/\\N/\\n) into a clean single line without cutting words
    or adding ellipsis, preserving valid ASS override tags `{...}` (§08)."""
    s = normalize_nfc(text)
    if not s:
        return ''
    # Replace CR/LF/CRLF and ASS hard/soft breaks (\N, \n) with spaces
    s = s.replace('\r\n', ' ').replace('\r', ' ').replace('\n', ' ')
    s = _ASS_BREAK_RE.sub(' ', s)
    # Collapse multiple spaces & trim surrounding stray quotes
    s = re.sub(r'[ \t\u00a0]+', ' ', s).strip()
    s = re.sub(r'\s+([,.;:!?])', r'\1', s)
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == '“' and s[-1] == '”')):
        inner = s[1:-1].strip()
        if inner and '"' not in inner:
            s = inner
    return s


def compute_aspect_budget(cw: int, ch: int, dur_ms: int, cfg: Optional[dict] = None) -> dict:
    """Compute aspect-ratio and time-based character & width budgets (§02)."""
    c = dict(DEFAULT_ONE_LINE_CONFIG)
    if cfg:
        c.update(cfg)
    w = max(1, int(cw or 1080))
    h = max(1, int(ch or 1920))
    ratio = float(w) / float(h)
    if ratio < 0.85:
        aspect_kind = '9:16'
        pref_min, pref_max, max_w_pct = 18, 28, 90.0
    elif ratio <= 1.15:
        aspect_kind = '1:1'
        pref_min, pref_max, max_w_pct = 22, 34, 88.0
    else:
        aspect_kind = '16:9'
        pref_min, pref_max, max_w_pct = 28, 42, 88.0

    dur_s = max(0.25, float(max(100, int(dur_ms or 1000))) / 1000.0)
    t_cps = max(10.0, float(c.get('target_cps', 17)))
    w_cps = max(t_cps, float(c.get('warning_cps', 19)))
    target_chars = max(6, int(math.floor(dur_s * t_cps)))
    warn_chars = max(8, int(math.floor(dur_s * w_cps)))
    # Cap target_chars gently toward aspect preferred max for long cues so 1 line stays readable
    guided_chars = min(warn_chars, max(pref_min, min(pref_max, target_chars)))
    return {
        'aspect_kind': aspect_kind,
        'pref_min': pref_min,
        'pref_max': pref_max,
        'max_width_pct': max_w_pct,
        'dur_s': round(dur_s, 3),
        'target_characters': target_chars,
        'warning_characters': warn_chars,
        'guided_characters': guided_chars,
    }


def _measure_pil_line_width(text: str, style: dict, font_px: float) -> float:
    """Measure true rendered pixel width of a single line including stroke, shadow & letter spacing (§02, §08)."""
    import subtitle_renderer as SR
    s = style or {}
    font = SR.get_pil_font(
        s.get('font', FM.DEFAULT_FONT_FAMILY),
        s.get('weight', 'Black'),
        bool(s.get('bold', True)),
        bool(s.get('italic', False)),
        max(8.0, float(font_px)),
    )
    outline_on = bool(s.get('outline_enabled', True))
    stroke_px = max(0, int(round(float(s.get('outline', 4))))) if outline_on else 0
    shadow_on = bool(s.get('shadow_enabled', True))
    shadow_px = max(0, int(round(float(s.get('shadow_dist', s.get('shadow', 2)))))) if shadow_on else 0
    spacing_extra = max(0.0, float(s.get('spacing', 0))) * max(0, len(text) - 1)

    dummy = Image.new('RGBA', (4, 4), (0, 0, 0, 0))
    draw = ImageDraw.Draw(dummy)
    try:
        bb = draw.textbbox((0, 0), text or ' ', font=font, stroke_width=stroke_px)
        ink_w = float(bb[2] - bb[0])
    except Exception:
        ink_w = float(len(text or ' ')) * float(font_px) * 0.54 + stroke_px * 2
    return max(0.0, ink_w + shadow_px + spacing_extra)


def measure_single_line_fit(
    text: str,
    style: Optional[dict],
    cw: int,
    ch: int,
    dur_ms: int,
    cfg: Optional[dict] = None,
) -> dict:
    """Measure real single-line pixel fit at output video resolution (cw, ch) (§02, §07 Step 2, §08)."""
    c = dict(DEFAULT_ONE_LINE_CONFIG)
    if cfg:
        c.update(cfg)
    s = style or {}
    raw_str = normalize_nfc(text)
    had_breaks = ('\n' in raw_str) or ('\r' in raw_str) or bool(_ASS_BREAK_RE.search(raw_str))
    clean_line = sanitize_single_line_text(raw_str)
    n_chars = unicode_char_count(clean_line)
    budget = compute_aspect_budget(cw, ch, dur_ms, c)
    cps = round(n_chars / budget['dur_s'], 1) if n_chars > 0 else 0.0

    # Safe horizontal width = min(style box_w, aspect max_width_pct) of output canvas width
    style_box_w = float(s.get('box_w', budget['max_width_pct']))
    max_w_pct = min(style_box_w, budget['max_width_pct']) if style_box_w > 0 else budget['max_width_pct']
    safe_max_px = max(120.0, float(max(1, int(cw or 1080))) * (max_w_pct / 100.0))

    base_size = max(10.0, float(s.get('size', 48)))
    ink_w = _measure_pil_line_width(clean_line, s, base_size)
    overflow_ratio = round(ink_w / safe_max_px, 3) if safe_max_px > 0 else 1.0
    fits_width = (ink_w <= safe_max_px)

    # §07 Step 5: Optional auto-shrink up to max_shrink_pct (default 10%) without distorting ratio
    recommended_size = int(round(base_size))
    fits_after_shrink = fits_width
    max_shrink = max(0, min(15, int(c.get('max_shrink_pct', 10))))
    if (not fits_width) and c.get('auto_shrink_font', True) and max_shrink > 0:
        min_size = max(10.0, base_size * (1.0 - max_shrink / 100.0))
        shrunk_w = _measure_pil_line_width(clean_line, s, min_size)
        if shrunk_w <= safe_max_px:
            # Find tightest integer font size >= min_size that fits
            est = max(min_size, math.floor(base_size * (safe_max_px / max(1.0, ink_w))))
            if _measure_pil_line_width(clean_line, s, est) <= safe_max_px:
                recommended_size = int(est)
            else:
                recommended_size = int(math.floor(min_size))
            fits_after_shrink = True

    reasons = []
    if had_breaks:
        reasons.append('Có ký tự xuống dòng')
    if not fits_width:
        reasons.append(f'Vượt chiều rộng khung ({int(ink_w)}px > {int(safe_max_px)}px)')
    if n_chars > 10 and cps > float(c.get('warning_cps', 19)):
        reasons.append(f'CPS cao ({cps:.1f} > {c.get("warning_cps", 19)})')

    needs_condense = (not fits_width) or (n_chars > 12 and cps > float(c.get('warning_cps', 19)))
    if fits_width and (not reasons):
        status = 'ok'
    elif fits_after_shrink and (n_chars <= 12 or cps <= float(c.get('warning_cps', 19))):
        status = 'ok_shrunk'
    elif not fits_after_shrink:
        status = 'overflow'
    else:
        status = 'review'

    return {
        'clean_line': clean_line,
        'had_breaks': had_breaks,
        'char_count': n_chars,
        'cps': cps,
        'ink_w': round(ink_w, 1),
        'safe_max_px': round(safe_max_px, 1),
        'overflow_ratio': overflow_ratio,
        'fits_width': fits_width,
        'fits_after_shrink': fits_after_shrink,
        'recommended_size': recommended_size,
        'needs_condense': needs_condense,
        'status': status,
        'reasons': reasons,
        'budget': budget,
    }


def verify_meaning_preserved(
    src_text: str,
    candidate_text: str,
    glossary: Optional[dict[str, str]] = None,
) -> tuple[bool, list[str]]:
    """Verify condensed single-line candidate preserved negation, numbers, proper nouns & clean VI (§04, §07)."""
    reasons = []
    src = normalize_nfc(src_text).strip()
    cand = sanitize_single_line_text(candidate_text)
    if not cand:
        return False, ['Bản dịch rút gọn bị trống']
    if _CJK_RE.search(cand):
        reasons.append('Còn ký tự ngôn ngữ nguồn')
    if cand.startswith('{') or cand.startswith('['):
        reasons.append('Dính cấu trúc JSON')

    # 1. Negation preservation (§04)
    if src and _SRC_NEG_RE.search(src) and not _VI_NEG_RE.search(cand):
        reasons.append('Mất từ phủ định')

    # 2. Arabic digit preservation (§04)
    if src:
        s_nums = set(_ARABIC_NUM_RE.findall(src))
        if s_nums:
            c_nums = set(_ARABIC_NUM_RE.findall(cand))
            missing = [n for n in (s_nums - c_nums) if len(n) >= 2]
            if missing:
                reasons.append(f'Mất số liệu ({", ".join(missing)})')

        # 3. Chinese quantity preservation (e.g. 两辆车 -> 2/hai, 三辆车 -> 3/ba)
        cand_low = cand.lower()
        for m in _ZH_QTY_RE.finditer(src):
            zh_d = m.group(1)
            variants = _ZH_NUM_MAP.get(zh_d, ())
            if variants and not any(v in cand_low for v in variants):
                reasons.append(f'Mất số lượng ({m.group(0)})')
                break

    # 4. Glossary proper-noun preservation (§04, §12)
    if glossary and src:
        cand_low = cand.lower()
        for g_src, g_dst in glossary.items():
            if g_src and g_dst and (g_src in src) and (g_dst.lower() not in cand_low):
                reasons.append(f'Sai/mất tên riêng ({g_src} → {g_dst})')
                break

    # 5. Reject Title-Case-Every-Word (§03)
    vi_words = [w for w in re.findall(r'[A-Za-zÀ-ỹ]+', cand) if len(w) >= 2]
    if len(vi_words) >= 5:
        cap_ratio = sum(1 for w in vi_words if w[0].isupper() and not w.isupper()) / float(len(vi_words))
        if cap_ratio >= 0.80:
            reasons.append('Viết hoa từng chữ (Title Case)')

    return (len(reasons) == 0), reasons


def condense_single_line_via_local_ai(
    src_text: str,
    cur_translation: str,
    dur_ms: int,
    style: Optional[dict],
    cw: int,
    ch: int,
    *,
    ctx_before: Optional[list[str]] = None,
    ctx_after: Optional[list[str]] = None,
    glossary: Optional[dict[str, str]] = None,
    model: str = '',
    cfg: Optional[dict] = None,
) -> dict:
    """Attempt up to `max_rewrite_attempts` (default 2) meaning-preserving single-line condensation
    using local Ollama Qwen3 (never sends to paid cloud automatically) (§07 Steps 3-4)."""
    c = dict(DEFAULT_ONE_LINE_CONFIG)
    if cfg:
        c.update(cfg)
    max_attempts = max(1, min(3, int(c.get('max_rewrite_attempts', 2))))
    fit0 = measure_single_line_fit(cur_translation, style, cw, ch, dur_ms, c)
    if not fit0['needs_condense']:
        return {'changed': False, 'text': fit0['clean_line'], 'fit': fit0, 'attempts': 0, 'reasons': []}

    try:
        import qwen_local as QL
    except Exception:
        return {'changed': False, 'text': fit0['clean_line'], 'fit': fit0, 'attempts': 0, 'reasons': ['Không có module qwen_local']}

    use_model = model
    if not use_model:
        try:
            avail = QL.models()
            for pref in ('qwen3:8b', 'qwen3:4b', 'translategemma:4b'):
                hit = next((x for x in avail if x == pref or x.startswith(pref.split(':')[0] + ':')), None)
                if hit:
                    use_model = hit
                    break
            if not use_model and avail:
                use_model = avail[0]
        except Exception:
            use_model = ''
    if not use_model:
        return {'changed': False, 'text': fit0['clean_line'], 'fit': fit0, 'attempts': 0, 'reasons': ['Chưa có model Ollama Local']}

    best_text = fit0['clean_line']
    best_fit = fit0
    target_chars = max(8, min(fit0['budget']['guided_characters'], max(8, fit0['char_count'] - 4)))
    last_reasons = []

    for attempt in range(1, max_attempts + 1):
        payload = {
            'source_text': normalize_nfc(src_text),
            'current_translation': best_text,
            'duration_ms': int(dur_ms),
            'target_characters': max(8, target_chars - (attempt - 1) * 3),
            'max_lines': 1,
            'context_before': (ctx_before or [])[-2:],
            'context_after': (ctx_after or [])[:2],
            'glossary': glossary or {},
        }
        body = {
            'model': use_model,
            'stream': False,
            'think': False,
            'options': {'temperature': float(c.get('temperature', 0.2)), 'num_predict': 120},
            'messages': [
                {'role': 'system', 'content': CONDENSE_ONE_LINE_PROMPT},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
            ],
        }
        try:
            resp = QL.request('/api/chat', body=body, timeout=30)
            raw_out = ((resp.get('message') or {}).get('content') or '').strip()
            cand = sanitize_single_line_text(re.sub(r'<think>.*?</think>', '', raw_out, flags=re.S))
        except Exception as exc:
            last_reasons = [str(exc)[:100]]
            break

        ok_meaning, m_reasons = verify_meaning_preserved(src_text, cand, glossary=glossary)
        if not ok_meaning:
            last_reasons = m_reasons
            continue
        cand_fit = measure_single_line_fit(cand, style, cw, ch, dur_ms, c)
        if cand_fit['ink_w'] < best_fit['ink_w']:
            best_text = cand_fit['clean_line']
            best_fit = cand_fit
            if not cand_fit['needs_condense']:
                return {'changed': True, 'text': best_text, 'fit': best_fit, 'attempts': attempt, 'reasons': []}

    return {
        'changed': (best_text != fit0['clean_line']),
        'text': best_text,
        'fit': best_fit,
        'attempts': max_attempts,
        'reasons': last_reasons,
    }


def apply_one_line_to_track(
    m: dict,
    track: str = 'S2',
    scope: str = 'Toàn bộ Track',
    selected_ids: Optional[set[str]] = None,
    current_clip_id: Optional[str] = None,
    protect_manual: bool = True,
    cfg: Optional[dict] = None,
) -> dict:
    """Apply Smart One Line formatting & width check across the selected scope in project `m` (§10).
    Returns summary counters; caller should invoke `ui.mark()` once before calling for atomic Undo."""
    import studio_core as C
    c = dict(DEFAULT_ONE_LINE_CONFIG)
    if cfg:
        c.update(cfg)
    cw, ch = C.canvas_dims(m)
    all_cues = C.subtitles(m, track)
    if not all_cues:
        return {'total': 0, 'updated': 0, 'fits_one_line': 0, 'overflow_review': 0, 'skipped_manual': 0}

    sel_set = set(selected_ids or ())
    if scope == 'Câu hiện tại' and current_clip_id:
        targets = [x for x in all_cues if x['id'] == current_clip_id]
    elif scope == 'Các câu đang chọn' and sel_set:
        targets = [x for x in all_cues if x['id'] in sel_set]
    elif scope == 'Từ câu hiện tại đến cuối Track' and current_clip_id:
        idx = next((i for i, x in enumerate(all_cues) if x['id'] == current_clip_id), 0)
        targets = all_cues[idx:]
    else:
        targets = all_cues

    updated = 0
    fits_n = 0
    overflow_n = 0
    skipped_m = 0

    for clip_obj in targets:
        if protect_manual and clip_obj.get('manual') and scope == 'Toàn bộ Track':
            skipped_m += 1
            fit_m = measure_single_line_fit(clip_obj.get('text', ''), clip_obj.get('style'), cw, ch, int(clip_obj['b']) - int(clip_obj['a']), c)
            if fit_m['fits_after_shrink']:
                fits_n += 1
            else:
                overflow_n += 1
            continue

        clean_t = sanitize_single_line_text(clip_obj.get('text', ''))
        st = clip_obj.setdefault('style', {})
        st['single_line'] = bool(c.get('single_line_enabled', True))
        if c.get('single_line_enabled', True):
            st['max_rows'] = 1
            st['wrap_mode'] = 'single_line'
        fit = measure_single_line_fit(clean_t, st, cw, ch, int(clip_obj['b']) - int(clip_obj['a']), c)
        if clean_t != clip_obj.get('text', ''):
            clip_obj['text'] = clean_t
            updated += 1
        elif st.get('max_rows') == 1:
            updated += 1
        if (not fit['fits_width']) and fit['fits_after_shrink'] and c.get('auto_shrink_font', True):
            st['one_line_effective_size'] = fit['recommended_size']
            fits_n += 1
            clip_obj['one_line_status'] = 'ok_shrunk'
        elif fit['fits_width']:
            st.pop('one_line_effective_size', None)
            fits_n += 1
            clip_obj['one_line_status'] = 'ok'
        else:
            st.pop('one_line_effective_size', None)
            overflow_n += 1
            clip_obj['one_line_status'] = 'overflow'

    return {
        'total': len(targets),
        'updated': updated,
        'fits_one_line': fits_n,
        'overflow_review': overflow_n,
        'skipped_manual': skipped_m,
    }
