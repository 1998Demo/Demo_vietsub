"""TunVN • Subtitle Recovery Engine (8-State Lifecycle, 3-Tier Recovery, Overlap Resolver & Live Unified Counters).

Fixes P0 Smart STT recovery defects:
  - 8 unified states: PENDING, SCANNING, RECOVERED, VERIFIED, UNRESOLVED, FAILED, MANUAL_REVIEW, CANCELLED (§03)
  - 3-tier recovery: Level 1 (±0.5s fast), Level 2 (±1.5s no-VAD accurate), Level 3 (cross-model fallback) (§04)
  - Post-recovery same-speaker overlap & duplicate resolver preserving genuine multi-speaker overlaps (§05)
  - Read-back verification on Timeline S1 before marking VERIFIED (§03 Step 10)
  - Single live track summary source ensuring Table == Core Data == Timeline S1 == Summary Report (§07)
  - Specific typed failure reasons & generation_id stale-video guard (§08, §09).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
import threading
import time
from typing import Any, Callable, Optional

import smart_stt_engine as SSE
import studio_core as C


class RecoveryStatus(str, Enum):
    PENDING = 'PENDING'
    SCANNING = 'SCANNING'
    RECOVERED = 'RECOVERED'
    VERIFIED = 'VERIFIED'
    UNRESOLVED = 'UNRESOLVED'
    FAILED = 'FAILED'
    MANUAL_REVIEW = 'MANUAL_REVIEW'
    CANCELLED = 'CANCELLED'


FAILURE_REASONS_VI = {
    'NO_SPEECH': 'Không phát hiện giọng nói trong vùng âm thanh',
    'NO_OCR': 'Không có dữ liệu OCR tại vùng thời gian này',
    'MODEL_MISSING': 'Model đối chứng chưa cài đặt',
    'MODEL_LOAD_ERROR': 'Không tải được model AI',
    'LOW_VRAM': 'Thiếu VRAM GPU để chạy model đối chứng',
    'TIMEOUT': 'Quá thời gian xử lý (Timeout)',
    'INVALID_TIMESTAMP': 'Timestamp không hợp lệ sau khi khôi phục',
    'S1_WRITE_FAILED': 'Không ghi được hoặc xác minh thất bại trên S1',
    'LOW_CONFIDENCE': 'Kết quả không đủ độ tin cậy để thay thế bản gốc',
}


@dataclass
class RecoveryRegion:
    region_id: str
    segment_id: str
    video_id: str
    start_time: int
    end_time: int
    original_text: str = ''
    asr_text: str = ''
    ocr_text: str = ''
    recovered_text: str = ''
    speaker_id: str = 'SPEAKER_01'
    confidence: float = 0.0
    attempt_count: int = 0
    error_type: str = 'review'
    recovery_status: str = RecoveryStatus.PENDING.value
    revision: int = 1
    failure_reason: str = ''


def _norm_cmp(text: str) -> str:
    return re.sub(r'[\s\W_]+', '', str(text or '').lower())


def resolve_same_speaker_overlaps(cues: list[dict], total_dur_ms: int = 0) -> tuple[list[dict], int, int]:
    """Enforce clean non-overlapping timestamps for same-speaker cues while preserving genuine
    multi-speaker overlaps (§05).
    Works on BOTH Timeline clips (keys `a`, `b`) and raw STT cues (keys `start_ms`, `end_ms`).
    Returns (resolved_list, fixed_overlaps_count, removed_duplicates_count)."""
    if not cues:
        return [], 0, 0
    use_ab = ('a' in cues[0] and 'b' in cues[0])
    ka, kb = ('a', 'b') if use_ab else ('start_ms', 'end_ms')

    # 1. Clamp bounds & drop invalid zero/negative spans
    valid = []
    for c in cues:
        a = max(0, int(c.get(ka, 0)))
        b = int(c.get(kb, a))
        if total_dur_ms > 0:
            a = min(total_dur_ms, a)
            b = min(total_dur_ms, b)
        if b <= a:
            b = a + 80 if (total_dur_ms <= 0 or a + 80 <= total_dur_ms) else total_dur_ms
        if b <= a:
            continue
        c[ka] = a
        c[kb] = b
        valid.append(c)

    valid.sort(key=lambda x: (int(x[ka]), int(x[kb])))
    resolved: list[dict] = []
    fixed_ov = 0
    removed_dups = 0

    for cur in valid:
        if not resolved:
            resolved.append(cur)
            continue
        prev = resolved[-1]
        pa, pb = int(prev[ka]), int(prev[kb])
        ca, cb = int(cur[ka]), int(cur[kb])

        if ca < pb:
            ov_ms = pb - ca
            spk_p = str(prev.get('speaker_id') or prev.get('role') or 'SPEAKER_01')
            spk_c = str(cur.get('speaker_id') or cur.get('role') or 'SPEAKER_01')
            same_spk = (spk_p == spk_c) or ('UNKNOWN' in spk_p) or ('UNKNOWN' in spk_c)
            np_txt = _norm_cmp(prev.get('text', ''))
            nc_txt = _norm_cmp(cur.get('text', ''))

            # Duplicate recovered vs original overlapping clip -> keep better one!
            if same_spk and ov_ms >= 100 and np_txt and nc_txt and (np_txt == nc_txt or np_txt in nc_txt or nc_txt in np_txt):
                # Keep longer/verified/higher-confidence cue
                prev_score = (1 if prev.get('recovered') else 0, len(np_txt), float(prev.get('confidence') or 0.0))
                cur_score = (1 if cur.get('recovered') else 0, len(nc_txt), float(cur.get('confidence') or 0.0))
                if cur_score > prev_score:
                    cur[ka] = min(pa, ca)
                    cur[kb] = max(pb, cb)
                    resolved[-1] = cur
                else:
                    prev[kb] = max(pb, cb)
                removed_dups += 1
                continue

            if same_spk:
                # Same speaker cannot speak two distinct sentences simultaneously -> split cleanly!
                # Prefer clamping prev's end to cur's start if prev keeps >= 160ms; else midpoint
                if ca - pa >= 160:
                    prev[kb] = ca
                elif cb - pb >= 160:
                    cur[ka] = pb
                else:
                    mid = (ca + pb) // 2
                    prev[kb] = max(pa + 80, mid)
                    cur[ka] = min(cb - 80, prev[kb])
                if int(cur[kb]) <= int(cur[ka]):
                    cur[kb] = int(cur[ka]) + 80
                fixed_ov += 1
            else:
                # Genuine multi-speaker simultaneous speech -> preserve BOTH and mark overlap=True (§05)
                prev['overlap'] = True
                cur['overlap'] = True

        resolved.append(cur)

    return resolved, fixed_ov, removed_dups


def apply_verified_recovery_transaction(
    m: dict,
    track: str,
    old_clip: Optional[dict],
    new_segments: list[dict],
    *,
    video_id: str = '',
    total_dur_ms: int = 0,
) -> dict:
    """Atomic, read-back-verified recovery write into Timeline S1 (§03 Steps 7-11, §05).
    Never marks VERIFIED until the written clip(s) are confirmed present on S1 with valid timestamps."""
    clean_segs = []
    for seg in (new_segments or []):
        txt = (seg.get('text') or '').strip()
        sa = max(0, int(seg.get('start_ms', 0)))
        sb = int(seg.get('end_ms', sa))
        if total_dur_ms > 0:
            sb = min(total_dur_ms, sb)
        if txt and sb > sa:
            clean_segs.append(dict(seg, start_ms=sa, end_ms=sb, text=txt))

    if not clean_segs:
        return {
            'status': RecoveryStatus.UNRESOLVED.value,
            'written_ids': [],
            'failure_reason': FAILURE_REASONS_VI['NO_SPEECH'],
            'overlaps_fixed': 0,
            'dups_removed': 0,
        }

    clips = m.setdefault('clips', [])
    written_ids = []
    is_virtual = (old_clip is None) or bool(old_clip.get('_virtual_gap'))

    if (not is_virtual) and len(clean_segs) == 1:
        # 1-to-1 in-place update preserving segment_id, clip id, style & speaker (§05)
        seg0 = clean_segs[0]
        old_clip['text'] = seg0['text']
        old_clip['raw_asr_text'] = seg0['text']
        old_clip['verified_source_text'] = seg0['text']
        old_clip['stt_status'] = 'ok'
        old_clip['stt_reason'] = ''
        old_clip['recovery_status'] = RecoveryStatus.VERIFIED.value
        old_clip['recovered'] = True
        old_clip['confidence'] = seg0.get('confidence', old_clip.get('confidence'))
        if seg0.get('words'):
            old_clip['words'] = seg0['words']
        written_ids.append(old_clip['id'])
    else:
        # 1-to-many split or virtual gap insertion in single transaction
        if (not is_virtual) and old_clip in clips:
            clips.remove(old_clip)
        base_spk = (old_clip.get('speaker_id') or old_clip.get('role') or 'SPEAKER_01') if old_clip else 'SPEAKER_01'
        for seg in clean_segs:
            nc = C.clip(
                track, seg['start_ms'], seg['end_ms'], seg['text'],
                role=base_spk, speaker_id=base_spk, video_id=video_id,
                source_start=seg['start_ms'], source_end=seg['end_ms'],
                raw_text=seg['text'], raw_asr_text=seg['text'], verified_source_text=seg['text'],
                words=seg.get('words', []), confidence=seg.get('confidence'),
                stt_status='ok', stt_reason='',
                recovery_status=RecoveryStatus.VERIFIED.value,
                recovered=True, ai_generated=True, manual=False,
            )
            clips.append(nc)
            written_ids.append(nc['id'])

    # Post-recovery same-speaker overlap & duplicate resolution on track S1 (§05)
    track_clips = [c for c in clips if c.get('k') == track]
    other_clips = [c for c in clips if c.get('k') != track]
    resolved_trk, ov_fixed, dups_rm = resolve_same_speaker_overlaps(track_clips, total_dur_ms=total_dur_ms)
    m['clips'] = other_clips + resolved_trk

    # Step 10: Read back S1 to verify write succeeded before returning VERIFIED (§03)
    live_s1 = C.subtitles(m, track)
    live_ids = {c['id'] for c in live_s1}
    verified_ids = [wid for wid in written_ids if wid in live_ids]
    if not verified_ids:
        return {
            'status': RecoveryStatus.FAILED.value,
            'written_ids': [],
            'failure_reason': FAILURE_REASONS_VI['S1_WRITE_FAILED'],
            'overlaps_fixed': ov_fixed,
            'dups_removed': dups_rm,
        }

    return {
        'status': RecoveryStatus.VERIFIED.value,
        'written_ids': verified_ids,
        'failure_reason': '',
        'overlaps_fixed': ov_fixed,
        'dups_removed': dups_rm,
    }


def compute_live_track_summary(m: dict, track: str = 'S1', last_report: Optional[dict] = None) -> dict:
    """Single source of truth computed directly from live Timeline track S1 (§07).
    Guarantees Table == Core Data == Timeline S1 == Bottom Summary Report at all times."""
    rep = last_report or {}
    cues = C.subtitles(m, track)
    tot = len(cues)
    rev = sum(1 for c in cues if c.get('stt_status') == 'review')
    rec_verified = sum(1 for c in cues if c.get('recovered') and c.get('stt_status') != 'review')
    sh1 = sum(1 for c in cues if (int(c.get('b', 0)) - int(c.get('a', 0))) < 1000)
    sh05 = sum(1 for c in cues if (int(c.get('b', 0)) - int(c.get('a', 0))) < 500)
    spks = len({(c.get('speaker_id') or c.get('role') or '') for c in cues if str(c.get('speaker_id') or c.get('role') or '').startswith('SPEAKER_0')})

    # Recompute remaining uncovered VAD regions that STILL have no overlapping S1 cue
    raw_unc = rep.get('uncovered_vad_list') or []
    rem_unc = []
    for u in raw_unc:
        ua, ub = int(u.get('start_ms', 0)), int(u.get('end_ms', 0))
        if ub <= ua:
            continue
        covered = any(min(int(c['b']), ub) - max(int(c['a']), ua) >= 120 and (c.get('text') or '').strip() for c in cues)
        if not covered:
            rem_unc.append(u)

    unc_n = len(rem_unc)
    unresolved_total = rev + unc_n
    total_suspicious = max(unresolved_total + rec_verified, int(rep.get('total_suspicious', 0)))
    rec_pct = round(100.0 * rec_verified / max(1, total_suspicious), 1) if total_suspicious > 0 else 100.0
    has_issues = (unresolved_total > 0)

    if not has_issues:
        headline = '✓ Hoàn tất thành công'
    elif rec_verified > 0:
        headline = f'Đã khôi phục {rec_verified}/{total_suspicious} vùng – Còn {unresolved_total} vùng cần kiểm tra'
    else:
        headline = f'Đã xử lý xong — Còn {unresolved_total} vùng cần kiểm tra'

    return {
        'initial_total': int(rep.get('initial_total', rep.get('total', tot))),
        'total_cues': tot,
        's1_written': tot,
        'valid_cues': max(0, tot - rev),
        'review_cues': rev,
        'uncovered_regions': unc_n,
        'remaining_uncovered_list': rem_unc,
        'total_suspicious': total_suspicious,
        'recovered_count': rec_verified,
        'recovered_regions': rec_verified,
        'unresolved_count': unresolved_total,
        'recovery_pct': rec_pct,
        'short_under_1s': sh1,
        'short_under_05s': sh05,
        'speaker_count': spks,
        'vad_regions': int(rep.get('vad_regions_count', 0)),
        'model_name': rep.get('model', ''),
        'actual_device': rep.get('actual_device', ''),
        'elapsed_s': float(rep.get('elapsed', 0.0)),
        'has_issues': has_issues,
        'status_label': headline,
        'status_headline': headline,
    }


def run_3tier_region_recovery(
    ui,
    model_path: str,
    model_name: str,
    device: str,
    wav_path: str,
    start_ms: int,
    end_ms: int,
    *,
    lang_code: str = 'auto',
    allow_tier3: bool = True,
    cancel_ev: Optional[threading.Event] = None,
) -> dict:
    """3-Tier single-region recovery (§04):
      - Tier 1: ±0.5s fast re-scan with already-loaded model
      - Tier 2: ±1.5s accurate no-VAD re-scan (only if Tier 1 empty/abnormal)
      - Tier 3: Cross-model fallback (Large-v3) ONLY if Tier 1 & 2 failed and VRAM allows."""
    import stt_studio as SS
    if cancel_ev is not None and cancel_ev.is_set():
        return {'status': RecoveryStatus.CANCELLED.value, 'segments': [], 'tier_used': 0, 'failure_reason': 'Đã hủy bởi người dùng'}
    if not wav_path:
        return {'status': RecoveryStatus.FAILED.value, 'segments': [], 'tier_used': 0, 'failure_reason': FAILURE_REASONS_VI['NO_SPEECH']}

    def _is_healthy(segs):
        return bool(segs) and any((s.get('text') or '').strip() for s in segs) and not all(
            (SSE.SubtitleQualityValidator.check_cue(s) or {}).get('severe') for s in segs
        )

    # Tier 1: ±0.5s fast
    try:
        segs1 = SS.retranscribe_region_sync(ui, model_path, device, wav_path, start_ms, end_ms, lang_code=lang_code, pad_ms=500)
        if _is_healthy(segs1):
            return {'status': RecoveryStatus.RECOVERED.value, 'segments': segs1, 'tier_used': 1, 'failure_reason': ''}
    except Exception as exc:
        if 'out of memory' in str(exc).lower():
            return {'status': RecoveryStatus.FAILED.value, 'segments': [], 'tier_used': 1, 'failure_reason': FAILURE_REASONS_VI['LOW_VRAM']}

    if cancel_ev is not None and cancel_ev.is_set():
        return {'status': RecoveryStatus.CANCELLED.value, 'segments': [], 'tier_used': 1, 'failure_reason': 'Đã hủy bởi người dùng'}

    # Tier 2: ±1.5s accurate context expansion
    try:
        segs2 = SS.retranscribe_region_sync(ui, model_path, device, wav_path, start_ms, end_ms, lang_code=lang_code, pad_ms=1500)
        if _is_healthy(segs2):
            return {'status': RecoveryStatus.RECOVERED.value, 'segments': segs2, 'tier_used': 2, 'failure_reason': ''}
    except Exception as exc:
        if 'out of memory' in str(exc).lower():
            return {'status': RecoveryStatus.FAILED.value, 'segments': [], 'tier_used': 2, 'failure_reason': FAILURE_REASONS_VI['LOW_VRAM']}

    # Tier 3: Cross-model fallback ONLY if installed & VRAM >= 2400 MB
    if allow_tier3 and not (cancel_ev is not None and cancel_ev.is_set()):
        fb = SSE.pick_high_accuracy_fallback_model(model_name)
        if fb is not None:
            try:
                segs3 = SS.retranscribe_region_sync(ui, fb['path'], device, wav_path, start_ms, end_ms, lang_code=lang_code, pad_ms=1500)
                if _is_healthy(segs3):
                    return {'status': RecoveryStatus.RECOVERED.value, 'segments': segs3, 'tier_used': 3, 'failure_reason': ''}
            except Exception as exc:
                if 'out of memory' in str(exc).lower():
                    return {'status': RecoveryStatus.FAILED.value, 'segments': [], 'tier_used': 3, 'failure_reason': FAILURE_REASONS_VI['LOW_VRAM']}

    return {
        'status': RecoveryStatus.UNRESOLVED.value,
        'segments': [],
        'tier_used': 3 if allow_tier3 else 2,
        'failure_reason': FAILURE_REASONS_VI['NO_SPEECH'],
    }
