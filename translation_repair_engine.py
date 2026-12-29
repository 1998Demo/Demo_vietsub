"""TunVN • Smart Translation Repair Engine, 20-Code Quality Validator, Animated Repair Button & Inline Toast.

Implements:
  - TranslationQualityValidator (TRANS_001..TRANS_020, definite errors vs needs-review, 1-count per cue)
  - Dedicated 20-rule Repair System Prompt + Structured JSON I/O (repair_translation)
  - SmartTranslationRepairController (singleton per Editor, auto-retry max 2 passes, local Ollama Qwen3 8B/4B
    default with temp=0.1 & think=False, atomic Undo, manual-edit/TTS/BGM preservation, session guard)
  - SmartRepairButton (34px Theme-synced rounded Canvas button with crisp vector SVG-like Refresh/Check/Alert,
    badge counter, 2-pulse highlight, <=30 FPS spin + bottom progress strip, 2.5s Mint success state)
  - InlineToastNotification (non-blocking bottom-right overlay above Timeline, zero focus steal, auto-hide 3.5s).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import re
import threading
import time
import tkinter as tk
from typing import Any, Callable, Optional

import ai_runtime_core as AIR
from studio_core import E, clip, subtitles

TRANSLATEGEMMA_MODEL = 'translategemma:4b'
REPAIR_MODEL_MODES = (
    'Tự động',
    'TranslateGemma 4B + Qwen3',
    'Chỉ Qwen3',
)

# ── DEFAULT CONFIGURATION (§17 — wired directly to runtime logic) ─────────────
DEFAULT_REPAIR_CONFIG = {
    'auto_detect_translation_errors': True,
    'auto_repair_translation': True,
    'repair_model_mode': 'Tự động',
    'max_auto_retries': 2,
    'repair_batch_size': 3,
    'repair_temperature': 0.1,
    'repair_context_before': 3,
    'repair_context_after': 3,
    'target_cps': 15,
    'warning_cps': 19,
    'max_subtitle_lines': 2,
    'preserve_manual_edits': True,
    'preserve_timestamps': True,
    'preserve_audio': True,
    'preserve_background_music': True,
    'inline_notification': True,
    'show_error_badge': True,
    'show_timeline_error_marker': True,
    'show_translation_result_dialog': False,
    'show_translation_summary_popup': False,
    'auto_open_ai_review': False,
    'auto_switch_tab_after_translation': False,
    'auto_retry_paid_provider': False,
}

# ── 20 ERROR CODES (§05) ──────────────────────────────────────────────────────
ERROR_CATALOG = {
    'TRANS_001': ('DEFINITE', 'Thiếu bản dịch'),
    'TRANS_002': ('DEFINITE', 'Nội dung bản dịch trống'),
    'TRANS_003': ('REVIEW', 'Còn ký tự ngôn ngữ nguồn chưa dịch'),
    'TRANS_004': ('REVIEW', 'Dịch quá dài so với thời lượng'),
    'TRANS_005': ('REVIEW', 'Vượt giới hạn CPS'),
    'TRANS_006': ('DEFINITE', 'Sai ánh xạ Subtitle ID'),
    'TRANS_007': ('REVIEW', 'Gộp nhiều câu thoại'),
    'TRANS_008': ('REVIEW', 'Dịch trùng lặp bất thường'),
    'TRANS_009': ('REVIEW', 'Nghi AI tự thêm nội dung'),
    'TRANS_010': ('REVIEW', 'Nghi ngờ sai ngữ nghĩa'),
    'TRANS_011': ('REVIEW', 'Sai tên nhân vật hoặc tên riêng'),
    'TRANS_012': ('REVIEW', 'Sai cách xưng hô'),
    'TRANS_013': ('REVIEW', 'Mất ý phủ định'),
    'TRANS_014': ('REVIEW', 'Sai số liệu hoặc đơn vị'),
    'TRANS_015': ('REVIEW', 'Bản dịch vượt quá 2 dòng hiển thị'),
    'TRANS_016': ('REVIEW', 'Thời lượng giọng đọc vượt thời gian cho phép'),
    'TRANS_017': ('DEFINITE', 'Phản hồi JSON không hợp lệ'),
    'TRANS_018': ('DEFINITE', 'Model không trả về kết quả'),
    'TRANS_019': ('DEFINITE', 'Bản dịch chứa lời giải thích hoặc suy luận AI'),
    'TRANS_020': ('REVIEW', 'Bản dịch chứa nội dung câu trước hoặc câu tiếp theo'),
}

DEFINITE_CODES = {k for k, (lvl, _) in ERROR_CATALOG.items() if lvl == 'DEFINITE'}

_CJK_RE = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')
_AI_META_RE = re.compile(
    r'(?i)(<think>|```|"translated_text"|"cueId"|"items"\s*:|bản dịch là\s*:|dịch sang tiếng việt|lưu ý\s*:|giải thích\s*:)'
)
_SRC_NEG_RE = re.compile(r'(没|没有|不|不是|别|不要|无|非|未|莫|\bno\b|\bnot\b|\bnever\b|\bdon\'t\b|\bcan\'t\b)', re.I)
_VI_NEG_RE = re.compile(
    r'(?i)\b(không|ko|chẳng|chả|chưa|đừng|chớ|hết|mất|đâu|nào|khỏi|miễn|vô|bất|thiếu|sai|nhầm|dừng|thôi)\b'
)
_NUM_RE = re.compile(r'\d+(?:[.,]\d+)?')

# ── DEDICATED 20-RULE REPAIR SYSTEM PROMPT (§08) ──────────────────────────────
REPAIR_SYSTEM_PROMPT = """Bạn là chuyên gia biên dịch và kiểm duyệt lời thoại phim chuyên nghiệp.
Bạn đang xử lý một câu phụ đề có bản dịch bị lỗi hoặc chưa đạt yêu cầu.
Hãy đọc kỹ câu gốc và dịch lại sang tiếng Việt.

Yêu cầu bắt buộc:
1. Dịch đúng nghĩa câu gốc.
2. Ưu tiên bản dịch ngắn gọn nhất nhưng vẫn giữ đầy đủ thông tin quan trọng.
3. Không tự thêm tình tiết.
4. Không suy diễn nội dung.
5. Không giải thích lời thoại.
6. Không gộp nội dung câu trước hoặc câu tiếp theo.
7. Ngữ cảnh chỉ dùng để xác định tình huống, nhân vật và cách xưng hô.
8. Giữ đúng chủ thể, hành động và đối tượng.
9. Giữ đúng ý phủ định, câu hỏi và mệnh lệnh.
10. Giữ đúng tên riêng, số liệu và chức danh.
11. Sử dụng lời thoại tiếng Việt tự nhiên.
12. Không sử dụng văn phong dài dòng.
13. Không thay đổi cảm xúc nhân vật.
14. Ưu tiên phù hợp với thời lượng lời thoại.
15. Câu ngắn phải được dịch ngắn gọn.
16. Không bỏ nghĩa quan trọng để đạt giới hạn ký tự.
17. Không sao chép lại bản dịch cũ nếu bản dịch đó sai.
18. Không cố thay đổi cách diễn đạt nếu bản dịch cũ đã chính xác và không cần sửa.
19. Không trả về lời giải thích hoặc suy luận.
20. Chỉ trả về JSON hợp lệ đúng ID được yêu cầu.

Ví dụ chuẩn:
- Câu gốc: 骨头没断 | Bản dịch sai: Đầu tôi không gãy, chỉ bị dơ, nghỉ một lúc rồi tôi vẫn làm được... | Bản dịch đúng: Xương không gãy.
- Câu gốc: 你疯了吗 | Bản dịch đúng: Anh điên à?
- Câu gốc: 赶紧走 | Bản dịch đúng: Đi mau!
- Câu gốc: 我没有骗你 | Bản dịch đúng: Tôi không lừa anh.

Trả về JSON duy nhất đúng dạng:
{"id": "<ID>", "translated_text": "<Lời dịch tiếng Việt sạch>", "needs_review": false}"""


@dataclass
class TranslationCueIssue:
    cue_id: str
    index_no: int
    track_id: str
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str
    cps: float
    warning_cps: float
    codes: list[str] = field(default_factory=list)
    severity: str = 'REVIEW'  # 'DEFINITE' | 'REVIEW'
    summary: str = ''
    s1_id: str = ''
    s2_id: str = ''
    pair_id: str = ''
    speaker_id: str = ''

    def tooltip_text(self) -> str:
        return (
            f"Câu số: {self.index_no}\n"
            f"Thời gian: {E.stamp(self.start_ms)}\n"
            f"Lỗi: {self.summary}\n"
            f"CPS: {self.cps:.0f}/{int(self.warning_cps)}\n"
            f"Thao tác: Chuột phải → Dịch lại câu này"
        )


def _match_s2_for_s1(s1_clip: dict, s2_by_pair: dict, s2_list: list[dict]) -> Optional[dict]:
    pid = s1_clip.get('pair', '')
    if pid and pid in s2_by_pair:
        return s2_by_pair[pid]
    sa, sb = int(s1_clip.get('a', 0)), int(s1_clip.get('b', 0))
    best = None
    best_ov = 0
    for c2 in s2_list:
        ov = min(sb, int(c2.get('b', 0))) - max(sa, int(c2.get('a', 0)))
        if ov > best_ov:
            best_ov = ov
            best = c2
    return best if best_ov >= 80 else None


class TranslationQualityValidator:
    """Fast O(N) 20-code translation quality validator (handles 10,000+ cues in milliseconds)."""

    def __init__(self, cfg: Optional[dict] = None):
        self.cfg = dict(DEFAULT_REPAIR_CONFIG)
        if cfg:
            self.cfg.update(cfg)

    def validate_single(
        self,
        s1_clip: Optional[dict],
        s2_clip: Optional[dict],
        index_no: int = 1,
        prev_s2_text: str = '',
        next_s2_text: str = '',
        prev_s1_text: str = '',
        protected_terms: Optional[set[str]] = None,
        video_glossary: Optional[dict[str, str]] = None,
    ) -> Optional[TranslationCueIssue]:
        if s2_clip is not None and s2_clip.get('trans_warn_ignored'):
            return None
        if s1_clip is not None and s1_clip.get('trans_warn_ignored'):
            return None

        ref = s2_clip or s1_clip
        if ref is None:
            return None
        a_ms = int(ref.get('a', 0))
        b_ms = int(ref.get('b', a_ms + 100))
        dur_s = max(0.25, (b_ms - a_ms) / 1000.0)
        src = (s1_clip.get('text', '') if s1_clip else '').strip()
        tr = (s2_clip.get('text', '') if s2_clip else '').strip()
        warn_cps = float(self.cfg.get('warning_cps', 19))
        max_lines = int(self.cfg.get('max_subtitle_lines', 2))

        codes: list[str] = []

        # TRANS_001: Missing translation
        if s1_clip is not None and src and s2_clip is None:
            codes.append('TRANS_001')
        # TRANS_002: Empty translation
        elif s2_clip is not None and not tr:
            codes.append('TRANS_002')

        cps = round(len(tr) / dur_s, 1) if tr else 0.0

        if tr:
            # TRANS_017 / TRANS_019: JSON / AI reasoning leakage
            if tr.startswith('{') or tr.startswith('[') or '"translated_text"' in tr:
                codes.append('TRANS_017')
            if _AI_META_RE.search(tr):
                codes.append('TRANS_019')

            # TRANS_003: Residual CJK characters
            if _CJK_RE.search(tr):
                codes.append('TRANS_003')

            # TRANS_015: Exceeds 2 display lines
            lines = [ln for ln in tr.splitlines() if ln.strip()]
            if len(lines) > max_lines or len(tr) > (42 * max_lines + 8):
                codes.append('TRANS_015')

            # TRANS_005: Exceeds CPS warning limit (ignore ultra-short <= 10-char interjections!)
            if len(tr) > 10 and cps > warn_cps:
                codes.append('TRANS_005')

            # TRANS_004 / TRANS_009: Translation too long / suspected added content relative to short source
            if src:
                is_cjk_src = bool(_CJK_RE.search(src))
                src_clean = re.sub(r'[\s\W_]+', '', src)
                tr_clean = re.sub(r'\s+', ' ', tr).strip()
                if is_cjk_src and len(src_clean) <= 6 and len(tr_clean) > max(42, len(src_clean) * 9):
                    codes.append('TRANS_009')
                    if 'TRANS_004' not in codes:
                        codes.append('TRANS_004')
                elif is_cjk_src and len(src_clean) > 0 and len(tr_clean) > max(68, len(src_clean) * 7.5):
                    codes.append('TRANS_004')
                elif (not is_cjk_src) and len(src_clean) >= 8 and len(tr_clean) > len(src) * 2.4 + 25:
                    codes.append('TRANS_004')

                # TRANS_007: Merged multiple sentences when source is 1 short sentence
                src_sents = len([x for x in re.split(r'[.!?。！？]+', src) if x.strip()])
                tr_sents = len([x for x in re.split(r'[.!?。！？]+', tr) if x.strip()])
                if src_sents <= 1 and tr_sents >= 3 and len(tr) > 55:
                    codes.append('TRANS_007')

                # TRANS_010: Mechanical Sino-Vietnamese calque check (e.g. 伤马 -> thương mã instead of ngựa bị thương)
                if ('伤马' in src or '傷馬' in src) and re.search(r'\bthương\s+mã\b', tr, re.I):
                    codes.append('TRANS_010')

                # TRANS_010: Abnormal Title-Case-Every-Word output (e.g. "Anh Phong Đang Đi Ra Khu Câu Cá") (§12)
                vi_words = [w for w in re.findall(r'[A-Za-zÀ-ỹ]+', tr) if len(w) >= 2]
                if len(vi_words) >= 5:
                    cap_ratio = sum(1 for w in vi_words if w[0].isupper() and not w.isupper()) / float(len(vi_words))
                    if cap_ratio >= 0.80:
                        codes.append('TRANS_010')

                # TRANS_011: Per-video proper-noun / terminology glossary consistency (§12)
                if video_glossary:
                    tr_low = tr.lower()
                    for g_src, g_dst in video_glossary.items():
                        if g_src and g_dst and (g_src in src) and (g_dst.lower() not in tr_low):
                            codes.append('TRANS_011')
                            break

                # TRANS_013: Negation loss
                if _SRC_NEG_RE.search(src) and not _VI_NEG_RE.search(tr):
                    codes.append('TRANS_013')

                # TRANS_014: Arabic digit mismatch
                s_nums = set(_NUM_RE.findall(src))
                if s_nums:
                    t_nums = set(_NUM_RE.findall(tr))
                    if s_nums and not (s_nums <= t_nums) and len(tr) > 6:
                        # Avoid false positive if written in Vietnamese words for small 1-digit numbers
                        big_missing = [n for n in (s_nums - t_nums) if len(n) >= 2]
                        if big_missing:
                            codes.append('TRANS_014')

            # TRANS_008: Abnormal consecutive duplicate when source differs
            if prev_s2_text and len(tr) >= 12 and tr.lower() == prev_s2_text.strip().lower():
                if not src or (prev_s1_text and src != prev_s1_text.strip()):
                    codes.append('TRANS_008')

            # TRANS_020: Neighbor bleed (contains long substring of previous/next translation)
            for nb in (prev_s2_text, next_s2_text):
                nb_s = (nb or '').strip()
                if len(nb_s) >= 18 and nb_s.lower() in tr.lower() and len(tr) > len(nb_s) + 8:
                    codes.append('TRANS_020')
                    break

        if not codes:
            return None

        # Deduplicate codes preserving order
        uniq_codes = list(dict.fromkeys(codes))
        sev = 'DEFINITE' if any(c in DEFINITE_CODES for c in uniq_codes) else 'REVIEW'
        summary = ', '.join(ERROR_CATALOG[c][1] for c in uniq_codes[:3])
        return TranslationCueIssue(
            cue_id=(s2_clip['id'] if s2_clip else s1_clip['id']),
            index_no=index_no,
            track_id=('S2' if s2_clip else 'S1'),
            start_ms=a_ms,
            end_ms=b_ms,
            source_text=src,
            translated_text=tr,
            cps=cps,
            warning_cps=warn_cps,
            codes=uniq_codes,
            severity=sev,
            summary=summary,
            s1_id=(s1_clip['id'] if s1_clip else ''),
            s2_id=(s2_clip['id'] if s2_clip else ''),
            pair_id=(ref.get('pair') or ''),
            speaker_id=(ref.get('speaker_id') or ref.get('role') or 'SPEAKER_01'),
        )

    def validate_project(self, m: dict, src_track: str = 'S1', dst_track: str = 'S2') -> list[TranslationCueIssue]:
        """Validate all translated cues in O(N) time (supports BOTH S1->S2 and Ghi đè S1 modes);
        each cue counted at most ONCE."""
        s1_list = subtitles(m, src_track)
        s2_list = subtitles(m, dst_track)
        if not s1_list and not s2_list:
            return []

        s2_by_pair = {c.get('pair'): c for c in s2_list if c.get('pair')}
        issues: list[TranslationCueIssue] = []
        v_gloss = m.get('video_glossary') if isinstance(m.get('video_glossary'), dict) else None

        # Ghi đè S1 mode: S2 is empty, S1 holds translated text and immutable_s1_snapshot holds original source!
        has_imm_snap = bool((m.get('immutable_s1_snapshot') or {})) or any(c.get('immutable_source_text') for c in s1_list)
        if s1_list and (not s2_list) and has_imm_snap:
            for i, c1 in enumerate(s1_list):
                orig_src = resolve_immutable_source_text(m, c1, None)
                fake_s1 = dict(c1, text=orig_src)
                prev_s2 = s1_list[i - 1].get('text', '') if i > 0 else ''
                next_s2 = s1_list[i + 1].get('text', '') if i + 1 < len(s1_list) else ''
                prev_s1 = resolve_immutable_source_text(m, s1_list[i - 1], None) if i > 0 else ''
                iss = self.validate_single(fake_s1, c1, index_no=i + 1, prev_s2_text=prev_s2, next_s2_text=next_s2, prev_s1_text=prev_s1, video_glossary=v_gloss)
                if iss is not None:
                    iss.track_id = 'S1'
                    iss.s1_id = c1['id']
                    iss.s2_id = c1['id']
                    issues.append(iss)
            return issues

        if s1_list:
            matched = [_match_s2_for_s1(c1, s2_by_pair, s2_list) for c1 in s1_list]
            for i, c1 in enumerate(s1_list):
                c2 = matched[i]
                prev_s2 = matched[i - 1].get('text', '') if (i > 0 and matched[i - 1]) else ''
                next_s2 = matched[i + 1].get('text', '') if (i + 1 < len(matched) and matched[i + 1]) else ''
                prev_s1 = s1_list[i - 1].get('text', '') if i > 0 else ''
                iss = self.validate_single(c1, c2, index_no=i + 1, prev_s2_text=prev_s2, next_s2_text=next_s2, prev_s1_text=prev_s1, video_glossary=v_gloss)
                if iss is not None:
                    issues.append(iss)
        else:
            for i, c2 in enumerate(s2_list):
                prev_s2 = s2_list[i - 1].get('text', '') if i > 0 else ''
                next_s2 = s2_list[i + 1].get('text', '') if i + 1 < len(s2_list) else ''
                iss = self.validate_single(None, c2, index_no=i + 1, prev_s2_text=prev_s2, next_s2_text=next_s2)
                if iss is not None:
                    issues.append(iss)
        return issues


def snapshot_immutable_sources(m: dict, src_track: str = 'S1') -> int:
    """Save immutable original source text/timing/role before in-place overwrite (Ghi đè S1)
    so repair ALWAYS reads the true original source (never reverse-translates Vietnamese)."""
    if not isinstance(m, dict):
        return 0
    snap = m.setdefault('immutable_s1_snapshot', {})
    saved = 0
    for c in subtitles(m, src_track):
        cid = c.get('id', '')
        if not cid:
            continue
        if cid not in snap:
            orig = (c.get('immutable_source_text') or c.get('raw_text') or c.get('text') or '').strip()
            if orig:
                snap[cid] = {
                    'cue_id': cid,
                    'source_text': orig,
                    'a': int(c.get('a', 0)),
                    'b': int(c.get('b', 0)),
                    'role': c.get('speaker_id') or c.get('role') or 'SPEAKER_01',
                    'lang': 'zh' if _CJK_RE.search(orig) else 'auto',
                }
                c['immutable_source_text'] = orig
                saved += 1
    return saved


def resolve_immutable_source_text(m: dict, s1_clip: Optional[dict], s2_clip: Optional[dict]) -> str:
    """Return the true immutable source text even if S1 was overwritten in-place (§04)."""
    snap = (m or {}).get('immutable_s1_snapshot') or {}
    for c in (s1_clip, s2_clip):
        if c is None:
            continue
        for key in ('immutable_source_text', 'verified_source_text', 'raw_asr_text'):
            val = (c.get(key) or '').strip()
            if val:
                return val
        rec = snap.get(c.get('id', ''))
        if rec and rec.get('source_text'):
            return str(rec['source_text']).strip()
    return (s1_clip.get('text', '') if s1_clip else '').strip()


def get_video_glossary(m: dict) -> dict[str, str]:
    """Return per-video proper-noun & term glossary dictionary (§12)."""
    g = (m or {}).get('video_glossary')
    return dict(g) if isinstance(g, dict) else {}


def set_video_glossary_term(m: dict, src_term: str, dst_term: str) -> dict[str, str]:
    """Persist a proper-noun / term mapping into project memory without hardcoding (§12)."""
    if not isinstance(m, dict):
        return {}
    g = m.setdefault('video_glossary', {})
    if src_term and dst_term:
        g[str(src_term).strip()] = str(dst_term).strip()
    return dict(g)


def build_repair_payload(
    cue_id: str,
    source_text: str,
    previous_translation: str,
    duration_ms: int,
    speaker_id: str,
    error_codes: list[str],
    context_before: list[str],
    context_after: list[str],
    target_cps: float = 15.0,
    warning_cps: float = 19.0,
    source_language: str = 'zh',
    target_language: str = 'vi',
    reference_vi: str = '',
) -> dict:
    """Build standardized JSON repair payload (§09 + optional TranslateGemma 4B reference_vi)."""
    dur_s = max(0.4, duration_ms / 1000.0)
    target_chars = max(8, min(58, int(round(dur_s * target_cps))))
    max_chars = max(12, min(76, int(round(dur_s * warning_cps))))
    payload = {
        'task': 'repair_translation',
        'source_language': source_language,
        'target_language': target_language,
        'target': {
            'id': str(cue_id),
            'source_text': str(source_text or ''),
            'previous_translation': str(previous_translation or ''),
            'duration_ms': int(duration_ms),
            'target_characters': target_chars,
            'max_characters': max_chars,
            'speaker_id': str(speaker_id or 'SPEAKER_01'),
            'errors': [ERROR_CATALOG.get(c, ('REVIEW', c))[1] for c in (error_codes or [])],
        },
        'context_before': list(context_before or []),
        'context_after': list(context_after or []),
    }
    if reference_vi:
        payload['reference_vi'] = str(reference_vi).strip()
        payload['target']['reference_vi'] = str(reference_vi).strip()
    return payload


def parse_repair_response(raw_text: str, expected_id: str) -> Optional[dict]:
    """Strictly parse and validate repair JSON output matching expected_id (§09)."""
    s = (raw_text or '').strip()
    if not s:
        return None
    s = re.sub(r'<think>.*?</think>', '', s, flags=re.S | re.I).strip()
    if '```' in s:
        m = re.search(r'```(?:json)?\s*(\{.*?\})\s*```', s, flags=re.S)
        if m:
            s = m.group(1)
    start = s.find('{')
    end = s.rfind('}')
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(s[start:end + 1])
    except Exception:
        return None
    if not isinstance(obj, dict):
        return None
    got_id = str(obj.get('id', '')).strip()
    if got_id and got_id != str(expected_id):
        return None
    txt = str(obj.get('translated_text') or obj.get('text') or '').strip()
    if not txt or _AI_META_RE.search(txt):
        return None
    return {
        'id': str(expected_id),
        'translated_text': txt,
        'needs_review': bool(obj.get('needs_review', False)),
    }


# ── SINGLETON SMART TRANSLATION REPAIR CONTROLLER (§03, §04, §06, §07, §13–§16)
class SmartTranslationRepairController:
    """Single shared controller for all '↻ Dịch lại câu lỗi' and '↻ Dịch lại câu đang chọn' buttons.
    - Never runs duplicate repair jobs (even if clicked 20 times)
    - Uses local Ollama Qwen3 8B (fallback 4B) by default (temp=0.1, think=False, zero paid-API switch)
    - Protects manual edits, timestamps, styles, TTS audio, and BGM
    - Single atomic Undo step + session/video fingerprint guard
    - Broadcasts state to all subscribed SmartRepairButton instances & InlineToastNotification."""

    def __init__(self, ui, cfg: Optional[dict] = None):
        self.ui = ui
        self.cfg = dict(DEFAULT_REPAIR_CONFIG)
        if cfg:
            self.cfg.update(cfg)
        self.validator = TranslationQualityValidator(self.cfg)
        self._lock = threading.Lock()
        self._running = False
        self._state = 'idle'  # idle | has_errors | running | success | remaining_errors | model_error
        self._issues: list[TranslationCueIssue] = []
        self._issue_by_clip: dict[str, TranslationCueIssue] = {}
        self._repaired_flash_until: dict[str, float] = {}  # clip_id -> monotonic expiry for Mint flash
        self._observers: list[Callable[[dict], None]] = []
        self._done_count = 0
        self._total_count = 0
        self._fixed_count = 0
        self._last_error_msg = ''
        self._cancel_mgr: Optional[AIR.CancellationManager] = None
        self._job_id = ''
        self._session_file = ''
        self._custom_repair_fn: Optional[Callable[[dict], Optional[dict]]] = None  # testable hook

    @property
    def is_running(self) -> bool:
        return self._running

    @property
    def issues(self) -> list[TranslationCueIssue]:
        return list(self._issues)

    def get_clip_issue(self, clip_id: str, pair_id: str = '') -> Optional[TranslationCueIssue]:
        iss = self._issue_by_clip.get(clip_id)
        if iss is not None:
            return iss
        if pair_id:
            return self._issue_by_clip.get(f'pair:{pair_id}')
        return None

    def is_recently_repaired(self, clip_id: str) -> bool:
        exp = self._repaired_flash_until.get(clip_id, 0.0)
        return time.monotonic() < exp

    def subscribe(self, fn: Callable[[dict], None]) -> None:
        if fn not in self._observers:
            self._observers.append(fn)
        try:
            fn(self.snapshot())
        except Exception:
            pass

    def unsubscribe(self, fn: Callable[[dict], None]) -> None:
        if fn in self._observers:
            self._observers.remove(fn)

    def snapshot(self) -> dict:
        return {
            'state': self._state,
            'error_count': len(self._issues),
            'done': self._done_count,
            'total': self._total_count,
            'fixed': self._fixed_count,
            'error_msg': self._last_error_msg,
            'tooltip': self._build_summary_tooltip(),
        }

    def _build_summary_tooltip(self) -> str:
        if self._state == 'model_error':
            return f'Kiểm tra model Ollama: {self._last_error_msg or "Không kết nối được"}'
        if not self._issues:
            return 'Không có câu phụ đề dịch lỗi.'
        by_reason: dict[str, int] = {}
        for iss in self._issues:
            r = iss.summary.split(',')[0].strip() if iss.summary else 'Cần kiểm tra'
            by_reason[r] = by_reason.get(r, 0) + 1
        top = ', '.join(f'{k} ({v})' for k, v in sorted(by_reason.items(), key=lambda x: -x[1])[:3])
        return f'Phát hiện {len(self._issues)} câu lỗi: {top}. Nhấn để chỉ dịch lại các câu lỗi.'

    def _broadcast(self) -> None:
        snap = self.snapshot()
        dead = []
        for fn in list(self._observers):
            try:
                fn(snap)
            except Exception:
                dead.append(fn)
        for d in dead:
            self.unsubscribe(d)

    def scan_project(self, notify_toast: bool = False) -> list[TranslationCueIssue]:
        """Run TranslationQualityValidator on current project and update all badges + timeline markers."""
        m = getattr(self.ui, 'm', {}) or {}
        found = self.validator.validate_project(m) if self.cfg.get('auto_detect_translation_errors', True) else []
        self._issues = found
        idx_map: dict[str, TranslationCueIssue] = {}
        for iss in found:
            idx_map[iss.cue_id] = iss
            if iss.s1_id:
                idx_map[iss.s1_id] = iss
            if iss.s2_id:
                idx_map[iss.s2_id] = iss
            if iss.pair_id:
                idx_map[f'pair:{iss.pair_id}'] = iss
        self._issue_by_clip = idx_map
        if not self._running:
            self._state = 'has_errors' if found else 'idle'
        self._broadcast()
        if notify_toast and self.cfg.get('inline_notification', True):
            toast = getattr(self.ui, 'inline_toast', None)
            if toast is not None:
                if found:
                    toast.show(
                        'warning',
                        f'Phát hiện {len(found)} câu cần kiểm tra',
                        self._build_summary_tooltip(),
                        action_text=f'Dịch lại {len(found)} câu',
                        action_cb=self.repair_errors,
                    )
                else:
                    n_s2 = len(subtitles(m, 'S2'))
                    toast.show('success', 'Dịch hoàn tất', f'Đã dịch {n_s2}/{n_s2} câu đạt yêu cầu.')
        return found

    def on_translation_completed(self, report: dict) -> None:
        """Called right after a full translation finishes: scans errors, auto-retries ONLY errored cues
        if enabled, and shows subtle inline toast — NEVER pops an AI review modal (§02, §06)."""
        found = self.scan_project(notify_toast=False)
        if found and self.cfg.get('auto_repair_translation', True):
            self.repair_errors(max_rounds=int(self.cfg.get('max_auto_retries', 2)), is_auto=True)
            return
        # No errors or auto-repair disabled -> show clean inline toast & status bar
        n_ok = int(report.get('written', 0) or len(subtitles(self.ui.m, 'S2')))
        n_req = max(n_ok, int(report.get('requested', n_ok)))
        toast = getattr(self.ui, 'inline_toast', None)
        if toast is not None and self.cfg.get('inline_notification', True):
            if found:
                toast.show(
                    'warning',
                    f'Phát hiện {len(found)} câu cần kiểm tra',
                    self._build_summary_tooltip(),
                    action_text=f'Dịch lại {len(found)} câu',
                    action_cb=self.repair_errors,
                )
            else:
                toast.show('success', 'Dịch hoàn tất', f'Đã dịch {n_ok}/{n_req} câu.')
        if hasattr(self.ui, 'bell') and self.ui.bell is not None:
            try:
                kind = 'Cảnh báo' if found else 'Xong'
                body = f'Đã dịch {n_ok}/{n_req} câu' + (f' • {len(found)} câu cần sửa' if found else ' • Không có lỗi')
                self.ui.bell.post(kind, 'Dịch phụ đề', body, action='ai_recovery')
            except Exception:
                pass

    def ignore_warning(self, target_clip: dict) -> None:
        if target_clip is None:
            return
        target_clip['trans_warn_ignored'] = True
        self.scan_project(notify_toast=False)
        if hasattr(self.ui, 'commit_ai_batch'):
            self.ui.commit_ai_batch(tracks_changed=[target_clip.get('k', 'S2')], preserve_playhead=True, keep_player_running=True)

    def _pick_local_ollama_model(self) -> str:
        """Prefer Qwen3 8B for high-accuracy repair if installed, else Qwen3 4B (§07)."""
        try:
            import ollama_manager as OM
            st = OM.OLLAMA.get_status(force=False)
            inst = list(st.installed_models or [])
            for pref in ('qwen3:8b', 'qwen3:4b'):
                for mname in inst:
                    if mname.lower().startswith(pref):
                        return mname
            if inst:
                return inst[0]
        except Exception:
            pass
        return 'qwen3:8b'

    def _call_repair_model(self, payload: dict, model_name: str) -> Optional[dict]:
        """Run single-cue high-precision repair via custom hook (tests) or Local Ollama Qwen3 (temp=0.1, think=False)."""
        if self._custom_repair_fn is not None:
            return self._custom_repair_fn(payload)

        import urllib.request
        url = 'http://127.0.0.1:11434/api/chat'
        body = {
            'model': model_name,
            'stream': False,
            'think': False,
            'options': {
                'temperature': float(self.cfg.get('repair_temperature', 0.1)),
                'num_predict': 120,
            },
            'messages': [
                {'role': 'system', 'content': REPAIR_SYSTEM_PROMPT},
                {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)},
            ],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=45.0) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='replace'))
        content = ((data.get('message') or {}).get('content') or '').strip()
        return parse_repair_response(content, payload['target']['id'])

    def repair_errors(self, max_rounds: int = 1, is_auto: bool = False) -> bool:
        """Repair ONLY detected errored cues (never re-translates valid cues, never duplicates jobs)."""
        with self._lock:
            if self._running:
                return False
            if not self._issues:
                self.scan_project(notify_toast=False)
            if not self._issues:
                return False
            targets = list(self._issues)
            self._running = True
            self._state = 'running'
            self._done_count = 0
            self._total_count = len(targets)
            self._fixed_count = 0
            self._last_error_msg = ''
            self._job_id = f'rep_{int(time.time() * 1000)}'
            self._session_file = (getattr(self.ui, 'm', {}) or {}).get('file', '')
            self._cancel_mgr = AIR.CancellationManager(job_id=self._job_id)

        self._broadcast()
        toast = getattr(self.ui, 'inline_toast', None)
        if toast is not None and self.cfg.get('inline_notification', True):
            toast.show('running', 'Đang tối ưu bản dịch', f'Đang xử lý 0/{len(targets)} câu lỗi…', auto_hide_ms=0)

        threading.Thread(
            target=self._run_repair_worker,
            args=(targets, max(1, min(2, int(max_rounds))), False, False),
            name=f'tunvn_trans_repair_{self._job_id[-6:]}',
            daemon=True,
        ).start()
        return True

    def repair_selected(self, selected_clips: list[dict], allow_overwrite_manual: bool = False, shorten_only: bool = False) -> bool:
        """Repair ONLY 1 or N selected clips from Timeline/Preview/Subtitle panel (§04)."""
        if not selected_clips:
            return False
        m = getattr(self.ui, 'm', {}) or {}
        s1_list = subtitles(m, 'S1')
        s2_list = subtitles(m, 'S2')
        s2_by_pair = {c.get('pair'): c for c in s2_list if c.get('pair')}
        s1_by_pair = {c.get('pair'): c for c in s1_list if c.get('pair')}

        targets: list[TranslationCueIssue] = []
        skipped_manual = 0
        for idx, c in enumerate(selected_clips, start=1):
            if c.get('k') not in ('S1', 'S2'):
                continue
            if c['k'] == 'S2':
                c2 = c
                c1 = s1_by_pair.get(c.get('pair', '')) or next((x for x in s1_list if x['a'] < c['b'] and x['b'] > c['a']), None)
            else:
                c1 = c
                c2 = _match_s2_for_s1(c1, s2_by_pair, s2_list)
            if c2 is not None and c2.get('manual') and self.cfg.get('preserve_manual_edits', True) and not allow_overwrite_manual:
                skipped_manual += 1
                continue
            src_txt = (c1.get('text', '') if c1 else c.get('text', '')).strip()
            tr_txt = (c2.get('text', '') if c2 else '').strip()
            if not src_txt:
                continue
            codes = ['TRANS_004'] if shorten_only else ['TRANS_010']
            existing = self.get_clip_issue(c['id'], c.get('pair', ''))
            if existing is not None and not shorten_only:
                codes = list(existing.codes)
            targets.append(TranslationCueIssue(
                cue_id=(c2['id'] if c2 else c1['id']),
                index_no=idx,
                track_id=('S2' if c2 else 'S1'),
                start_ms=int(c['a']),
                end_ms=int(c['b']),
                source_text=src_txt,
                translated_text=tr_txt,
                cps=0.0,
                warning_cps=float(self.cfg.get('warning_cps', 19)),
                codes=codes,
                severity='REVIEW',
                summary=('Rút gọn khớp khẩu hình' if shorten_only else 'Dịch lại theo yêu cầu'),
                s1_id=(c1['id'] if c1 else ''),
                s2_id=(c2['id'] if c2 else ''),
                pair_id=(c.get('pair') or ''),
                speaker_id=(c.get('speaker_id') or c.get('role') or 'SPEAKER_01'),
            ))

        if not targets:
            if skipped_manual > 0:
                toast = getattr(self.ui, 'inline_toast', None)
                if toast is not None:
                    toast.show('warning', f'Đã bảo vệ {skipped_manual} câu sửa thủ công', 'Câu đã khóa thủ công sẽ không bị ghi đè tự động.')
            return False

        with self._lock:
            if self._running:
                return False
            self._running = True
            self._state = 'running'
            self._done_count = 0
            self._total_count = len(targets)
            self._fixed_count = 0
            self._last_error_msg = ''
            self._job_id = f'sel_{int(time.time() * 1000)}'
            self._session_file = m.get('file', '')
            self._cancel_mgr = AIR.CancellationManager(job_id=self._job_id)

        self._broadcast()
        threading.Thread(
            target=self._run_repair_worker,
            args=(targets, 1, True, allow_overwrite_manual),
            name=f'tunvn_trans_sel_{self._job_id[-6:]}',
            daemon=True,
        ).start()
        return True

    def _has_translategemma(self) -> bool:
        try:
            import urllib.request
            with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=2.5) as resp:
                models = [str(m.get('name', '')).lower() for m in json.loads(resp.read().decode()).get('models', [])]
            return any(m.startswith('translategemma:4b') or m == 'translategemma:latest' for m in models)
        except Exception:
            return False

    def _call_translategemma(self, source_text: str) -> str:
        """Stage-1 plain-text Chinese -> Vietnamese reference via local Ollama translategemma:4b (NO JSON format)."""
        if getattr(self, '_custom_gemma_fn', None) is not None:
            return str(self._custom_gemma_fn(source_text) or '').strip()
        import urllib.request
        url = 'http://127.0.0.1:11434/api/chat'
        prompt = (
            'Translate the following Chinese movie dialogue into natural, concise Vietnamese. '
            'Output ONLY the Vietnamese translation, no explanation:\n\n' + str(source_text).strip()
        )
        body = {
            'model': TRANSLATEGEMMA_MODEL,
            'stream': False,
            'options': {'temperature': 0.0, 'num_predict': 96},
            'messages': [{'role': 'user', 'content': prompt}],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
            method='POST',
        )
        with urllib.request.urlopen(req, timeout=45.0) as resp:
            data = json.loads(resp.read().decode('utf-8', errors='replace'))
        return ((data.get('message') or {}).get('content') or '').strip()

    def _run_repair_worker(self, initial_targets: list[TranslationCueIssue], max_rounds: int, is_manual_sel: bool, allow_overwrite_manual: bool):
        model_name = self._pick_local_ollama_model()
        m_snap = getattr(self.ui, 'm', {}) or {}
        s1_all = subtitles(m_snap, 'S1')
        s1_idx = {c['id']: i for i, c in enumerate(s1_all)}
        ctx_b_n = int(self.cfg.get('repair_context_before', 3))
        ctx_a_n = int(self.cfg.get('repair_context_after', 3))

        # Grouped Stage-1 TranslateGemma 4B reference pass (runs ALL CJK cues first to avoid model thrashing!)
        repair_mode = str(self.cfg.get('repair_model_mode', 'Tự động'))
        ref_vi_map: dict[str, str] = {}
        cjk_targets = [t for t in initial_targets if _CJK_RE.search(t.source_text or '')]
        use_gemma = False
        if cjk_targets and repair_mode != 'Chỉ Qwen3' and self._custom_repair_fn is None:
            has_gm = (getattr(self, '_custom_gemma_fn', None) is not None) or self._has_translategemma()
            if repair_mode == 'TranslateGemma 4B + Qwen3' and not has_gm:
                self.ui.q.put(lambda: (
                    self._commit_repairs_on_ui({}, True, 'Chưa tải translategemma:4b — hãy chạy Cai_SuaDich.cmd', allow_overwrite_manual),
                    setattr(self, '_running', False),
                    self._broadcast(),
                ))
                return
            use_gemma = has_gm
        elif cjk_targets and getattr(self, '_custom_gemma_fn', None) is not None and repair_mode != 'Chỉ Qwen3':
            use_gemma = True

        if use_gemma:
            for t in cjk_targets:
                if self._cancel_mgr and self._cancel_mgr.is_cancelled:
                    break
                try:
                    rv = self._call_translategemma(t.source_text)
                    if rv:
                        ref_vi_map[t.cue_id] = rv
                except Exception:
                    break

        pending = list(initial_targets)
        updates: dict[str, dict] = {}
        model_failed = False
        err_msg = ''
        last_emit = 0.0

        for round_idx in range(max_rounds):
            if not pending or (self._cancel_mgr and self._cancel_mgr.is_cancelled):
                break
            next_pending: list[TranslationCueIssue] = []
            for idx, iss in enumerate(pending):
                if self._cancel_mgr and self._cancel_mgr.is_cancelled:
                    break
                if self._session_file and (getattr(self.ui, 'm', {}) or {}).get('file', '') != self._session_file:
                    break

                pos = s1_idx.get(iss.s1_id, -1)
                ctx_before = [resolve_immutable_source_text(m_snap, s1_all[j], None) for j in range(max(0, pos - ctx_b_n), pos)] if pos >= 0 else []
                ctx_after = [resolve_immutable_source_text(m_snap, s1_all[j], None) for j in range(pos + 1, min(len(s1_all), pos + 1 + ctx_a_n))] if pos >= 0 else []

                payload = build_repair_payload(
                    cue_id=iss.cue_id,
                    source_text=iss.source_text,
                    previous_translation=iss.translated_text,
                    duration_ms=max(200, iss.end_ms - iss.start_ms),
                    speaker_id=iss.speaker_id,
                    error_codes=iss.codes,
                    context_before=ctx_before,
                    context_after=ctx_after,
                    target_cps=float(self.cfg.get('target_cps', 15)),
                    warning_cps=float(self.cfg.get('warning_cps', 19)),
                    reference_vi=ref_vi_map.get(iss.cue_id, ''),
                )

                try:
                    res = self._call_repair_model(payload, model_name)
                except Exception as exc:
                    model_failed = True
                    err_msg = str(exc)
                    # Stop issuing further failing requests immediately (§14)
                    break

                if res and res.get('translated_text'):
                    # Validate candidate before accepting (§06, §09)
                    fake_s1 = {'id': iss.s1_id or iss.cue_id, 'a': iss.start_ms, 'b': iss.end_ms, 'text': iss.source_text}
                    fake_s2 = {'id': iss.s2_id or iss.cue_id, 'a': iss.start_ms, 'b': iss.end_ms, 'text': res['translated_text']}
                    recheck = self.validator.validate_single(fake_s1, fake_s2, index_no=iss.index_no)
                    if recheck is None or recheck.severity != 'DEFINITE':
                        updates[iss.cue_id] = {
                            's1_id': iss.s1_id,
                            's2_id': iss.s2_id,
                            'pair_id': iss.pair_id,
                            'start_ms': iss.start_ms,
                            'end_ms': iss.end_ms,
                            'speaker_id': iss.speaker_id,
                            'new_text': res['translated_text'],
                            'needs_review': bool(recheck is not None),
                        }
                        if recheck is not None and not is_manual_sel:
                            iss.translated_text = res['translated_text']
                            iss.codes = list(recheck.codes)
                            next_pending.append(iss)
                    else:
                        next_pending.append(iss)
                else:
                    next_pending.append(iss)

                self._done_count = min(self._total_count, idx + 1)
                now = time.monotonic()
                if now - last_emit >= 0.125:  # 5–8 Hz throttle (§15)
                    last_emit = now
                    self.ui.q.put(self._broadcast)

            if model_failed:
                break
            pending = next_pending

        def _commit_ui():
            try:
                self._commit_repairs_on_ui(updates, model_failed, err_msg, allow_overwrite_manual)
            finally:
                with self._lock:
                    self._running = False
                self._broadcast()

        self.ui.q.put(_commit_ui)

    def _commit_repairs_on_ui(self, updates: dict[str, dict], model_failed: bool, err_msg: str, allow_overwrite_manual: bool):
        ui = self.ui
        m = getattr(ui, 'm', {}) or {}
        # Stale session / video change guard (§15)
        if self._session_file and m.get('file', '') != self._session_file:
            self._state = 'idle'
            return

        fixed = 0
        if updates:
            if hasattr(ui, 'mark'):
                ui.mark()  # Single atomic Undo step (§16)
            clips = m.get('clips', [])
            clip_by_id = {c['id']: c for c in clips}
            a1_clips = [c for c in clips if c.get('k') == 'A1']
            now_m = time.monotonic()

            for _cid, upd in updates.items():
                c2 = clip_by_id.get(upd['s2_id']) if upd['s2_id'] else None
                if c2 is not None:
                    if c2.get('manual') and self.cfg.get('preserve_manual_edits', True) and not allow_overwrite_manual:
                        continue
                    old_txt = c2.get('text', '')
                    if old_txt != upd['new_text']:
                        c2['text'] = upd['new_text']
                        c2['needs_review'] = upd['needs_review']
                        c2['trans_warn_ignored'] = False
                        self._repaired_flash_until[c2['id']] = now_m + 2.5
                        # Mark paired A1 TTS clip stale WITHOUT deleting existing voice or BGM (§13)
                        for a1 in a1_clips:
                            if (c2.get('pair') and a1.get('pair') == c2.get('pair')) or (a1['a'] < c2['b'] and a1['b'] > c2['a']):
                                if not a1.get('manual'):
                                    a1['tts_stale'] = True
                                    a1['obsolete'] = True
                        fixed += 1
                else:
                    # Missing S2 clip -> create cleanly preserving S1 timestamp & speaker_id!
                    pid = upd['pair_id'] or f'p_{int(time.time() * 1000)}_{fixed}'
                    if upd['s1_id'] and upd['s1_id'] in clip_by_id:
                        clip_by_id[upd['s1_id']]['pair'] = pid
                    nc = clip(
                        'S2', upd['start_ms'], upd['end_ms'], upd['new_text'],
                        role=upd['speaker_id'], speaker_id=upd['speaker_id'], pair=pid,
                        needs_review=upd['needs_review'], ai_generated=True, manual=False,
                    )
                    clips.append(nc)
                    self._repaired_flash_until[nc['id']] = now_m + 2.5
                    fixed += 1

            # Non-blocking UI commit: NEVER stops Player, NEVER loses Playhead (§15)
            if fixed > 0:
                if hasattr(ui, 'commit_ai_batch'):
                    ui.commit_ai_batch(tracks_changed=['S2'], preserve_playhead=True, keep_player_running=True)
                elif hasattr(ui, 'draw'):
                    ui.draw()

        self._fixed_count = fixed
        self._last_error_msg = err_msg

        # Re-scan project to update exact remaining errors
        rem = self.validator.validate_project(m) if self.cfg.get('auto_detect_translation_errors', True) else []
        self._issues = rem
        idx_map: dict[str, TranslationCueIssue] = {}
        for iss in rem:
            idx_map[iss.cue_id] = iss
            if iss.s1_id:
                idx_map[iss.s1_id] = iss
            if iss.s2_id:
                idx_map[iss.s2_id] = iss
            if iss.pair_id:
                idx_map[f'pair:{iss.pair_id}'] = iss
        self._issue_by_clip = idx_map

        toast = getattr(ui, 'inline_toast', None)
        if model_failed:
            self._state = 'model_error'
            if toast is not None and self.cfg.get('inline_notification', True):
                toast.show('error', 'Kiểm tra model Ollama', f'Đã giữ nguyên dữ liệu hiện tại ({err_msg[:60]}).')
        elif len(rem) == 0:
            self._state = 'success'
            if toast is not None and self.cfg.get('inline_notification', True):
                toast.show('success', f'Đã sửa thành công {fixed} câu' if fixed else 'Không còn câu lỗi', 'Bản dịch đã khớp và cập nhật lên Timeline.')
            # Return to ready state after 2.5s (§10)
            if hasattr(ui, 'r') and ui.r.winfo_exists():
                ui.r.after(2500, self._settle_success_state)
        else:
            self._state = 'remaining_errors'
            if toast is not None and self.cfg.get('inline_notification', True):
                toast.show(
                    'warning',
                    f'Còn {len(rem)} câu lỗi' + (f' (đã sửa {fixed} câu)' if fixed else ''),
                    self._build_summary_tooltip(),
                    action_text=f'Dịch lại {len(rem)} câu',
                    action_cb=self.repair_errors,
                )

    def _settle_success_state(self):
        if not self._running and self._state == 'success':
            self._state = 'has_errors' if self._issues else 'idle'
            self._broadcast()


# ── ANIMATED VECTOR REPAIR BUTTON (§03, §10) ──────────────────────────────────
class SmartRepairButton(tk.Canvas):
    """Theme-synced 34px rounded vector button with SVG-style Refresh/Check/Alert icon,
    Badge counter, 2-pulse alert, <=30 FPS spin + bottom progress strip, and Tooltip."""

    def __init__(self, parent, ui, controller: SmartTranslationRepairController, compact: bool = False):
        self.ui = ui
        self.tm = ui.tm
        self.ctrl = controller
        self.compact = compact
        self._bw = 152 if compact else 186
        self._bh = 34
        p = self.tm.colors
        super().__init__(parent, width=self._bw, height=self._bh, bg=parent.cget('bg'), bd=0, highlightthickness=0, cursor='hand2')

        self._snap = controller.snapshot()
        self._hover = False
        self._angle = 0.0
        self._pulse_step = 0
        self._anim_id = None
        self._tip_win = None
        self._last_err_cnt = 0

        self.bind('<Enter>', self._on_enter)
        self.bind('<Leave>', self._on_leave)
        self.bind('<Button-1>', self._on_click)
        self.bind('<Destroy>', self._on_destroy)

        controller.subscribe(self._on_state)
        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme, owner=self)
        self._redraw()

    def _on_destroy(self, _e=None):
        self._stop_anim()
        self._hide_tip()
        try:
            self.ctrl.unsubscribe(self._on_state)
        except Exception:
            pass

    def _stop_anim(self):
        if self._anim_id is not None:
            try:
                self.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None

    def _on_theme(self, _tm=None):
        if self.winfo_exists():
            try:
                self.configure(bg=self.master.cget('bg'))
            except Exception:
                pass
            self._redraw()

    def _on_state(self, snap: dict):
        if not self.winfo_exists():
            return
        prev_cnt = self._last_err_cnt
        self._snap = dict(snap)
        new_cnt = int(snap.get('error_count', 0))
        self._last_err_cnt = new_cnt
        st = snap.get('state', 'idle')
        if st == 'running':
            self._start_spin()
        elif st in ('has_errors', 'remaining_errors') and new_cnt > 0 and new_cnt != prev_cnt:
            self._start_pulse()
        else:
            self._stop_anim()
            self._redraw()

    def _start_spin(self):
        self._stop_anim()
        def _tick():
            if not self.winfo_exists() or self._snap.get('state') != 'running':
                self._anim_id = None
                return
            self._angle = (self._angle + 18.0) % 360.0
            self._redraw()
            self._anim_id = self.after(40, _tick)  # 25 FPS (<= 30 FPS §10)
        _tick()

    def _start_pulse(self):
        self._stop_anim()
        self._pulse_step = 12  # 2 smooth pulses (~600ms total)
        def _tick():
            if not self.winfo_exists() or self._pulse_step <= 0:
                self._pulse_step = 0
                self._anim_id = None
                self._redraw()
                return
            self._pulse_step -= 1
            self._redraw()
            self._anim_id = self.after(55, _tick)
        _tick()

    def _on_enter(self, _e=None):
        self._hover = True
        self._redraw()
        self._show_tip()

    def _on_leave(self, _e=None):
        self._hover = False
        self._redraw()
        self._hide_tip()

    def _show_tip(self):
        self._hide_tip()
        txt = self._snap.get('tooltip', '')
        if not txt or not self.winfo_exists():
            return
        try:
            p = self.tm.colors
            tw = tk.Toplevel(self)
            tw.overrideredirect(True)
            tw.attributes('-topmost', True)
            x = self.winfo_rootx()
            y = self.winfo_rooty() - 32
            tw.geometry(f'+{x}+{max(8, y)}')
            tk.Label(tw, text=txt, bg=p['card_bg'], fg=p['text_primary'], font=('Segoe UI', -10),
                     padx=8, pady=4, relief='solid', bd=1).pack()
            self._tip_win = tw
        except Exception:
            pass

    def _hide_tip(self):
        if self._tip_win is not None:
            try:
                self._tip_win.destroy()
            except Exception:
                pass
            self._tip_win = None

    def _on_click(self, _e=None):
        st = self._snap.get('state', 'idle')
        if st == 'running':
            return
        if st == 'model_error':
            try:
                import ollama_manager as OM
                OM.open_ollama_model_manager(self.winfo_toplevel(), self.ui)
            except Exception:
                pass
            return
        if self._snap.get('error_count', 0) > 0:
            self.ctrl.repair_errors(max_rounds=1)
        else:
            self.ctrl.scan_project(notify_toast=True)

    def _round_rect(self, x1, y1, x2, y2, r, **kw):
        pts = [x1+r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y2-r, x2, y2, x2-r, y2, x1+r, y2, x1, y2, x1, y2-r, x1, y1+r, x1, y1]
        return self.create_polygon(pts, smooth=True, **kw)

    def _redraw(self):
        if not self.winfo_exists():
            return
        self.delete('all')
        p = self.tm.colors
        st = self._snap.get('state', 'idle')
        cnt = int(self._snap.get('error_count', 0))
        done = int(self._snap.get('done', 0))
        tot = max(1, int(self._snap.get('total', 1)))
        fixed = int(self._snap.get('fixed', 0))

        bg = p['hover_bg'] if self._hover else p['card_bg']
        border = p['border_primary']
        fg = p['text_primary']
        ico_col = p['accent']
        badge_bg = None
        badge_txt = ''

        if st == 'success':
            bg = p['accent_bg']
            border = '#2DD4BF'
            ico_col = '#2DD4BF'
            lbl = f'Đã sửa {fixed} câu' if fixed else 'Không có lỗi'
        elif st == 'running':
            border = p['accent']
            lbl = f'Đang sửa {done}/{tot}'
        elif st == 'model_error':
            border = p['status_err']
            ico_col = p['status_err']
            lbl = 'Kiểm tra model'
        elif st in ('has_errors', 'remaining_errors') and cnt > 0:
            pulse_on = (self._pulse_step % 4) in (1, 2)
            border = '#FF9F43' if (pulse_on or st == 'remaining_errors') else p['status_warn']
            ico_col = '#FF9F43'
            badge_bg = '#E67E22' if st == 'remaining_errors' else '#E74C3C'
            badge_txt = f'{cnt:02d}' if cnt < 100 else '99+'
            lbl = (f'Còn {cnt} câu lỗi' if st == 'remaining_errors' else 'Dịch lại câu lỗi')
        else:
            lbl = 'Không có lỗi' if (cnt == 0 and self._last_err_cnt == 0 and st == 'idle' and not self.compact) else 'Dịch lại câu lỗi'

        self._round_rect(1, 1, self._bw - 1, self._bh - 1, 7, fill=bg, outline=border, width=1.4)

        # Crisp vector icon (16px) on left
        cx, cy, r = 18, self._bh // 2, 6
        if st == 'success':
            self.create_line(cx - 5, cy, cx - 1, cy + 4, cx + 6, cy - 4, fill=ico_col, width=2.2, capstyle='round', joinstyle='round')
        elif st == 'model_error':
            self.create_oval(cx - r, cy - r, cx + r, cy + r, outline=ico_col, width=1.8)
            self.create_line(cx, cy - 3, cx, cy + 1, fill=ico_col, width=1.8)
            self.create_oval(cx - 1, cy + 3, cx + 1, cy + 4, fill=ico_col, outline='')
        else:
            start_a = -self._angle if st == 'running' else 35
            self.create_arc(cx - r, cy - r, cx + r, cy + r, start=start_a, extent=275, style='arc', outline=ico_col, width=1.8)
            rad = math.radians(start_a)
            ax, ay = cx + r * math.cos(rad), cy - r * math.sin(rad)
            self.create_polygon(ax, ay - 3, ax + 4, ay + 1, ax - 1, ay + 3, fill=ico_col, outline='')

        self.create_text(32, self._bh // 2, text=lbl, anchor='w', fill=fg, font=('Segoe UI Semibold', -11))

        if badge_bg and badge_txt:
            bx2 = self._bw - 8
            bx1 = bx2 - max(24, len(badge_txt) * 8 + 10)
            self._round_rect(bx1, 8, bx2, self._bh - 8, 6, fill=badge_bg, outline='')
            self.create_text((bx1 + bx2) // 2, self._bh // 2, text=badge_txt, fill='#FFFFFF', font=('Segoe UI Bold', -10))

        # Thin bottom progress bar while running (§10)
        if st == 'running':
            frac = max(0.08, min(1.0, done / float(tot)))
            pw = int((self._bw - 10) * frac)
            self.create_rectangle(5, self._bh - 4, 5 + pw, self._bh - 2, fill=p['accent'], outline='')


# ── NON-BLOCKING INLINE TOAST NOTIFICATION (§11) ──────────────────────────────
class InlineToastNotification:
    """Subtle bottom-right inline toast inside Editor (above Timeline/status bar).
    - Never steals keyboard focus, never blocks mouse clicks outside itself
    - Auto-hides in 3.5s, coalesces multiple notifications into one, has optional action button & X close."""

    def __init__(self, ui):
        self.ui = ui
        self.tm = ui.tm
        self._frame: Optional[tk.Frame] = None
        self._hide_id = None

    def show(self, kind: str, title: str, body: str = '', action_text: str = '',
             action_cb: Optional[Callable[[], None]] = None, auto_hide_ms: int = 3800):
        root = getattr(self.ui, 'r', None)
        if root is None or not root.winfo_exists():
            return
        self.hide()
        p = self.tm.colors
        accent_map = {
            'success': '#2DD4BF',
            'warning': '#FF9F43',
            'error': p.get('status_err', '#FF5268'),
            'running': p.get('accent', '#39D9C4'),
        }
        ico_map = {'success': '✓', 'warning': '⚠', 'error': '!', 'running': '↻'}
        col = accent_map.get(kind, p['accent'])
        ico = ico_map.get(kind, '•')

        f = tk.Frame(root, bg=p['card_bg'], padx=12, pady=8, highlightthickness=1, highlightbackground=col)
        self._frame = f

        top = tk.Frame(f, bg=p['card_bg'])
        top.pack(fill='x')
        tk.Label(top, text=f'{ico}  {title}', bg=p['card_bg'], fg=col, font=('Segoe UI Semibold', -11), anchor='w').pack(side='left', fill='x', expand=True)
        tk.Button(top, text='✕', command=self.hide, bg=p['card_bg'], fg=p['text_muted'],
                  activebackground=p['hover_bg'], bd=0, padx=4, cursor='hand2', font=('Segoe UI', -10)).pack(side='right')

        if body:
            tk.Label(f, text=body, bg=p['card_bg'], fg=p['text_secondary'], font=('Segoe UI', -10),
                     anchor='w', justify='left', wraplength=280).pack(fill='x', pady=(2, 0))

        if action_text and action_cb is not None:
            def _do():
                self.hide()
                action_cb()
            tk.Button(f, text=f'↻  {action_text}', command=_do, bg=p['accent'], fg=p['active_button_text'],
                      bd=0, padx=10, pady=4, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(anchor='e', pady=(6, 0))

        # Place at bottom-right above Timeline/status bar without stealing focus
        f.place(relx=1.0, rely=1.0, x=-18, y=-42, anchor='se')
        f.lift()

        if auto_hide_ms and auto_hide_ms > 0:
            self._hide_id = root.after(auto_hide_ms, self.hide)

    def hide(self):
        root = getattr(self.ui, 'r', None)
        if self._hide_id is not None and root is not None:
            try:
                root.after_cancel(self._hide_id)
            except Exception:
                pass
            self._hide_id = None
        if self._frame is not None:
            try:
                self._frame.destroy()
            except Exception:
                pass
            self._frame = None
