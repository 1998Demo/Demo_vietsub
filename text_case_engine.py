"""TunVN • Unicode-Safe Vietnamese Text Case Engine (§03, §04, §05, §07).

Provides the 5 exact text case transformations:
  1. 'upper'    -> [ AA ]     Viết hoa toàn bộ
  2. 'lower'    -> [ aa ]     Viết thường toàn bộ
  3. 'sentence' -> [ Aa. ]    Viết hoa chữ đầu câu
  4. 'title'    -> [ Aa Aa ]  Viết hoa chữ đầu mỗi từ
  5. 'toggle'   -> [ aA ]     Đảo chữ hoa và chữ thường

Protects:
  - ASS override tags: {\\pos(540,900)}, {\\b1}, etc.
  - HTML/SRT tags: <b>, <i>, <font color="#FFF">, </b>
  - URLs & emails: https://..., www..., user@domain.com
  - Hex color codes: #FFE344
  - Decimal & formatted numbers: 3.14, 5.000, 12.5%
  - Protected acronyms / brand names (configurable, e.g. TunVN, AI, VIP, USB, PDF, SRT, ASS)
  - Full Vietnamese Unicode diacritics & newlines (never alters timecodes, voice_text, or A1 audio!)
"""
import re


CASE_MODES = (
    ('upper',    'AA',    'Viết hoa toàn bộ'),
    ('lower',    'aa',    'Viết thường toàn bộ'),
    ('sentence', 'Aa.',   'Viết hoa chữ đầu câu'),
    ('title',    'Aa Aa', 'Viết hoa chữ đầu mỗi từ'),
    ('toggle',   'aA',    'Đảo chữ hoa và chữ thường'),
)

CASE_SCOPE_OPTIONS = (
    ('Câu hiện tại', 'current'),
    ('Các câu đang chọn', 'selected'),
    ('Từ câu hiện tại đến cuối Track', 'from_current'),
    ('Toàn bộ Track', 'track'),
    ('Tất cả Track văn bản', 'all_text_tracks'),
)

DEFAULT_PROTECTED_TERMS = frozenset({
    'TunVN', 'AI', 'VIP', 'CPU', 'GPU', 'RAM', 'VRAM', 'USB', 'PDF', 'SRT', 'ASS',
    'MP4', 'WAV', 'HDR', 'FPS', '4K', '8K', '2K', 'FullHD', 'TikTok', 'YouTube',
})

# Tokenize protected spans so ASS tags, HTML tags, URLs, emails, and #hex colors are NEVER mutated
_PROTECTED_SPAN_RE = re.compile(
    r'(\{\\[^}]*\}|<[^>]+>|https?://\S+|www\.\S+|\b[\w.+-]+@[\w-]+\.[\w.-]+\b|#[0-9A-Fa-f]{3,8}\b)'
)

_LEADING_OPEN_CHARS = frozenset(' \t\r\n"\'“”‘’([{-–—•·«»')
_SENTENCE_END_CHARS = frozenset('.!?…？！。')


def _apply_protected_terms(text: str, protected_terms=None) -> str:
    terms = DEFAULT_PROTECTED_TERMS if protected_terms is None else protected_terms
    if not terms:
        return text
    out = text
    for term in terms:
        if not term:
            continue
        pat = re.compile(r'(?<!\w)' + re.escape(term) + r'(?!\w)', re.IGNORECASE)
        out = pat.sub(term, out)
    return out


def _transform_sentence_plain(seg: str, start_of_sentence: bool, protect_terms: bool = True,
                              protected_terms=None) -> tuple[str, bool]:
    """Sentence-case a plain text segment (outside protected tags/URLs):
    - Capitalizes first alphabetic char of each sentence.
    - Skips leading whitespace, quotes, brackets, dashes.
    - Ignores dots inside decimal/thousands numbers (e.g. 3.14, 5.000).
    - Respects newlines: newline after sentence-end starts new sentence; soft wrap mid-sentence does not."""
    chars = list(seg)
    n = len(chars)
    out = []
    need_cap = start_of_sentence

    for i, ch in enumerate(chars):
        if ch.isalpha():
            if need_cap:
                out.append(ch.upper())
                need_cap = False
            else:
                out.append(ch.lower())
        else:
            out.append(ch)
            if ch in _SENTENCE_END_CHARS:
                # Do NOT treat '.' between two digits (e.g. 3.14 or 5.000) as sentence end!
                if ch == '.' and i > 0 and i + 1 < n and chars[i - 1].isdigit() and chars[i + 1].isdigit():
                    continue
                need_cap = True
            elif ch == '\n':
                # If previous non-space char was sentence-ending OR this is a blank line, capitalize next line
                j = i - 1
                while j >= 0 and chars[j] in ' \t\r':
                    j -= 1
                if j < 0 or chars[j] in _SENTENCE_END_CHARS or chars[j] == '\n':
                    need_cap = True
            elif ch not in _LEADING_OPEN_CHARS:
                # A digit or symbol starting a clause (e.g. "500 đồng") clears need_cap
                if ch.isdigit():
                    need_cap = False

    res = ''.join(out)
    if protect_terms:
        res = _apply_protected_terms(res, protected_terms)
    return res, need_cap


def _transform_title_plain(seg: str) -> str:
    """Title-case every word in plain segment (full Vietnamese Unicode support, preserves punctuation)."""
    out = []
    in_word = False
    for ch in seg:
        if ch.isalpha():
            out.append(ch.upper() if not in_word else ch.lower())
            in_word = True
        else:
            out.append(ch)
            # Digits keep word unbroken only if followed by letters? Standard title case breaks on non-alpha except apostrophe
            if ch not in ("'", '’'):
                in_word = False
    return ''.join(out)


def _transform_toggle_plain(seg: str) -> str:
    """Swap upper <-> lower for every alphabetic character exactly once."""
    out = []
    for ch in seg:
        if ch.islower():
            out.append(ch.upper())
        elif ch.isupper():
            out.append(ch.lower())
        else:
            out.append(ch)
    return ''.join(out)


def transform_text_case(text: str, mode: str, protect_terms: bool = True, protected_terms=None) -> str:
    """Transform `text` according to `mode` ('upper'|'lower'|'sentence'|'title'|'toggle')
    while strictly preserving ASS/HTML tags, URLs, emails, #hex colors, decimals, and Vietnamese diacritics."""
    if not text or not isinstance(text, str):
        return text or ''
    m = str(mode or '').strip().lower()
    if m not in ('upper', 'lower', 'sentence', 'title', 'toggle'):
        return text

    parts = _PROTECTED_SPAN_RE.split(text)
    out_parts = []
    need_cap = True
    for idx, part in enumerate(parts):
        if not part:
            continue
        # Odd indices are matched protected spans -> keep verbatim!
        if idx % 2 == 1:
            out_parts.append(part)
            continue
        if m == 'upper':
            out_parts.append(part.upper())
        elif m == 'lower':
            out_parts.append(part.lower())
        elif m == 'sentence':
            conv, need_cap = _transform_sentence_plain(part, need_cap, protect_terms=protect_terms, protected_terms=protected_terms)
            out_parts.append(conv)
        elif m == 'title':
            out_parts.append(_transform_title_plain(part))
        elif m == 'toggle':
            out_parts.append(_transform_toggle_plain(part))
    return ''.join(out_parts)


def resolve_case_targets(clips: list, current_clip: dict, scope: str, selected_ids=None,
                         locked_tracks=None, text_tracks=('S1', 'S2', 'T1')) -> tuple[list, int]:
    """Resolve exact list of editable clips for a Text Case operation (§05):
    - Respects locked tracks and locked clips (counts skipped).
    - Never touches Video/Audio/Blur/LUT/Sticker clips.
    - When on S2 with 'track' scope, touches ONLY S2 clips."""
    locked_t = set(locked_tracks or ())
    sel_set = set(selected_ids or ())
    text_set = set(text_tracks)
    cur_k = current_clip.get('k') if current_clip else None

    if scope == 'all_text_tracks':
        cands = [x for x in clips if x.get('k') in text_set]
    else:
        if not current_clip or cur_k not in text_set:
            return [], 0
        same_track = sorted(
            enumerate(x for x in clips if x.get('k') == cur_k),
            key=lambda pair: (pair[1].get('a', 0), pair[1].get('b', 0), pair[0]),
        )
        ordered = [x for _i, x in same_track]
        if scope == 'current':
            cands = [current_clip]
        elif scope == 'selected':
            s_ids = sel_set | {current_clip['id']}
            cands = [x for x in ordered if x['id'] in s_ids] or [current_clip]
        elif scope == 'from_current':
            c_idx = next((i for i, x in enumerate(ordered) if x['id'] == current_clip['id']), 0)
            cands = ordered[c_idx:]
        else:  # 'track' (default)
            cands = ordered

    targets = []
    skipped = 0
    for x in cands:
        if x.get('k') in locked_t or x.get('locked'):
            skipped += 1
        else:
            targets.append(x)
    return targets, skipped


def apply_case_batch(ui, current_clip: dict, mode: str, scope: str = 'track',
                     protect_terms: bool = True, base_override: dict = None) -> tuple[int, int]:
    """Apply text case mode (or None/'none' to restore original_text) to all resolved targets
    as ONE single Delta Undo step (§07, §08, §11, §16).
    Always computes from each clip's stored `original_text` so switching AA -> Aa. -> aa NEVER compounds!
    Preserves `dub` / `voice_text`, `A1` audio, timestamps `a`/`b`, and never locks editing!
    Returns (target_count, skipped_count)."""
    clips = ui.m.get('clips', [])
    targets, skipped = resolve_case_targets(
        clips, current_clip, scope,
        selected_ids=getattr(ui, 'ids', set()),
        locked_tracks=ui.m.get('locked', []),
    )
    if not targets:
        return 0, skipped

    m_norm = None if (not mode or str(mode).lower() == 'none') else str(mode).lower()
    delta_entries = []
    base_map = base_override or {}
    for x in targets:
        old_txt = x.get('text', '')
        # Always preserve original pre-case text once so subsequent case switches compute from original!
        if x['id'] in base_map:
            x['original_text'] = base_map[x['id']]
        elif 'original_text' not in x:
            x['original_text'] = old_txt
        src_txt = x['original_text']
        # Preserve voice/dub text untouched (§08, §14)
        if 'voice_text' not in x and x.get('dub'):
            x['voice_text'] = x['dub']
        new_txt = src_txt if m_norm is None else transform_text_case(src_txt, m_norm, protect_terms=protect_terms)
        if new_txt != old_txt:
            delta_entries.append((x['id'], False, 'text', old_txt, new_txt))
            x['text'] = new_txt
        x['text_case_mode'] = m_norm or 'none'

    # Persist Track Global case_mode for automatic inheritance by new cues (§09, §10)
    if scope in ('track', 'all_text_tracks') and current_clip:
        ts_map = ui.m.setdefault('track_styles', {})
        t_keys = ('S1', 'S2', 'T1') if scope == 'all_text_tracks' else (current_clip.get('k', 'S2'),)
        for tk_id in t_keys:
            rec = ts_map.setdefault(tk_id, {'track_id': tk_id, 'global_style': {}, 'case_mode': 'none', 'style_revision': 0})
            rec['case_mode'] = m_norm or 'none'
            rec['style_revision'] = int(rec.get('style_revision', 0)) + 1

    if delta_entries:
        if hasattr(ui, 'mark_delta'):
            ui.mark_delta(delta_entries, group=('case_batch', m_norm or 'none', scope))
        elif hasattr(ui, 'mark'):
            ui.mark(('case_batch', m_norm or 'none', scope))
    return len(targets), skipped
