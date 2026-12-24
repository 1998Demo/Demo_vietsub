from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from core.models import Segment

_SRT_TIME_RE = re.compile(r"^(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})$")


def stamp_ms(n: int) -> str:
    """Định dạng mili giây sang chuỗi SRT HH:MM:SS,mmm (tương thích src/core.ts stamp)."""
    v = max(0, int(n))
    h = v // 3_600_000
    m = (v // 60_000) % 60
    s = (v // 1_000) % 60
    f = v % 1_000
    return f"{h:02d}:{m:02d}:{s:02d},{f:03d}"


def parse_srt_ms(text: str) -> int:
    """Chuyển chuỗi thời gian SRT HH:MM:SS,mmm sang mili giây nguyên."""
    m = _SRT_TIME_RE.match((text or "").strip())
    if not m:
        raise ValueError(f"Sai mã thời gian: {text!r}")
    h, mn, sec, ms_part = (int(g) for g in m.groups())
    return ((h * 60 + mn) * 60 + sec) * 1000 + ms_part


def geometry(start_ms: int, end_ms: int, pixels_per_second: float) -> tuple[float, float]:
    """Tọa độ content (left, width) thống nhất: xContent = ms * pps / 1000."""
    pps = max(0.001, float(pixels_per_second))
    left = float(start_ms) * pps / 1000.0
    width = max(0.0, float(end_ms - start_ms) * pps / 1000.0)
    return left, width


def target_ms(x_content: float, pixels_per_second: float, limit_ms: int) -> int:
    """Nội suy ngược tọa độ X (content) -> mili giây, chặn trong [0, limit_ms]."""
    pps = max(0.001, float(pixels_per_second))
    raw = int(round(float(x_content) * 1000.0 / pps))
    return max(0, min(max(0, int(limit_ms)), raw))


def bounds(start_ms: int, end_ms: int, video_duration_ms: int) -> str:
    """Kiểm tra biên câu thoại so với thời lượng video thực (tương thích src/core.ts bounds)."""
    if video_duration_ms <= 0 or end_ms <= video_duration_ms:
        return ""
    return "Ngoài video" if start_ms >= video_duration_ms else "Vượt cuối video"


@dataclass(frozen=True)
class VoiceRangeResult:
    start: int
    end: int
    before: int
    after: int


def voice_range(start_ms: int, duration_ms: int, video_duration_ms: int) -> VoiceRangeResult:
    """Tính phạm vi thực của track giọng lồng (kể cả độ lệch âm/dương và phần vượt cuối video)."""
    st = int(start_ms)
    dur = max(0, int(duration_ms))
    lim = max(0, int(video_duration_ms))
    return VoiceRangeResult(
        start=max(0, st),
        end=max(0, st + dur),
        before=max(0, -st),
        after=max(0, (st + dur) - lim) if lim > 0 else 0,
    )


def audio_position(clock_ms: int, offset_ms: int, duration_ms: int) -> int | None:
    """Tính vị trí phát thực trong file âm thanh theo đồng hồ player và độ lệch (ms)."""
    t = int(clock_ms) - int(offset_ms)
    return t if 0 <= t < int(duration_ms) else None


def retime_segment(seg: Segment, start_str: str, end_str: str, video_duration_ms: int) -> Segment:
    """Chỉnh mốc thời gian 1 câu an toàn (giữ nguyên đối tượng gốc, kiểm tra 0 <= start < end <= D)."""
    st = parse_srt_ms(start_str)
    en = parse_srt_ms(end_str)
    if st < 0 or st >= en or (video_duration_ms > 0 and en > video_duration_ms):
        raise ValueError("Cần 0 ≤ bắt đầu < kết thúc ≤ thời lượng video")
    return Segment(
        index=seg.index,
        start_ms=st,
        end_ms=en,
        source_text=seg.source_text,
        translated_text=seg.translated_text,
        speaker_id=seg.speaker_id,
        id=seg.id,
        ass_meta=dict(seg.ass_meta),
        tts_audio_path=seg.tts_audio_path,
        tts_duration_ms=seg.tts_duration_ms,
        tts_speed_applied=seg.tts_speed_applied,
        duration_warning=seg.duration_warning,
    )


def shift_segments(segments: list[Segment], delta_ms: int, video_duration_ms: int) -> list[Segment]:
    """Dịch toàn bộ mốc theo độ lệch cố định delta_ms; từ chối nếu làm mất câu ở đầu hoặc cuối video."""
    if not segments:
        raise ValueError("Không có câu phụ đề để dịch mốc.")
    delta = int(delta_ms)
    out: list[Segment] = []
    for s in segments:
        ns = s.start_ms + delta
        ne = s.end_ms + delta
        if ns < 0 or (video_duration_ms > 0 and ne > video_duration_ms):
            raise ValueError("Dịch mốc này sẽ làm mất câu ở đầu hoặc cuối video.")
        out.append(
            Segment(
                index=s.index,
                start_ms=ns,
                end_ms=ne,
                source_text=s.source_text,
                translated_text=s.translated_text,
                speaker_id=s.speaker_id,
                id=s.id,
                ass_meta=dict(s.ass_meta),
                tts_audio_path=s.tts_audio_path,
                tts_duration_ms=s.tts_duration_ms,
                tts_speed_applied=s.tts_speed_applied,
                duration_warning=s.duration_warning,
            )
        )
    return out


def apply_translation_reply(
    segments: list[Segment],
    expected_job_id: str,
    reply_job_id: str,
    items: list[dict[str, Any]],
) -> list[Segment]:
    """Áp dụng bản dịch từ backend có chặn callback của job cũ, thiếu câu hoặc trùng ID, giữ bản dịch đã sửa tay."""
    if reply_job_id != expected_job_id:
        raise ValueError(f"Sai tác vụ (job cũ '{reply_job_id}' != '{expected_job_id}')")
    missing = [s for s in segments if not (s.translated_text or "").strip()]
    by_id: dict[int, str] = {}
    for it in items:
        cid = int(it["id"])
        txt = str(it.get("vi", "") or "")
        if cid in by_id or not txt.strip():
            raise ValueError("Sai danh sách câu dịch (trùng ID hoặc nội dung rỗng)")
        by_id[cid] = txt.strip()
    if len(by_id) != len(missing) or any(s.index not in by_id for s in missing):
        raise ValueError("Sai danh sách câu dịch (thiếu hoặc dư câu)")
    result: list[Segment] = []
    for s in segments:
        if (s.translated_text or "").strip():
            result.append(s)
        else:
            s_copy = Segment(
                index=s.index,
                start_ms=s.start_ms,
                end_ms=s.end_ms,
                source_text=s.source_text,
                translated_text=by_id[s.index],
                speaker_id=s.speaker_id,
                id=s.id,
                ass_meta=dict(s.ass_meta),
                tts_audio_path=s.tts_audio_path,
                tts_duration_ms=s.tts_duration_ms,
                tts_speed_applied=s.tts_speed_applied,
                duration_warning=s.duration_warning,
            )
            result.append(s_copy)
    return result


@dataclass
class SyncWarning:
    warning_id: str
    track_id: str
    cue_id: int | None
    code: str
    severity: str  # "error" | "warning"
    message: str
    overflow_ms: int = 0
    start_ms: int = 0
    end_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "warning_id": self.warning_id,
            "track_id": self.track_id,
            "cue_id": self.cue_id,
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "overflow_ms": self.overflow_ms,
            "start_ms": self.start_ms,
            "end_ms": self.end_ms,
        }


@dataclass
class TimelineSyncAudit:
    video_duration_ms: int
    display_extent_ms: int
    voice_offset_ms: int
    dubbed_audio_duration_ms: int
    warnings: list[SyncWarning] = field(default_factory=list)

    @property
    def warning_count(self) -> int:
        return len(self.warnings)

    @property
    def has_overflow(self) -> bool:
        return any(w.code in ("OVERFLOW_VIDEO_END", "BEYOND_VIDEO", "TTS_OVERFLOW_VIDEO") for w in self.warnings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_duration_ms": self.video_duration_ms,
            "display_extent_ms": self.display_extent_ms,
            "voice_offset_ms": self.voice_offset_ms,
            "dubbed_audio_duration_ms": self.dubbed_audio_duration_ms,
            "warning_count": self.warning_count,
            "has_overflow": self.has_overflow,
            "warnings": [w.to_dict() for w in self.warnings],
        }


def audit_timeline_sync(
    segments: list[Segment],
    video_duration_ms: int,
    *,
    dubbed_audio_duration_ms: int = 0,
    voice_offset_ms: int = 0,
    job_id: str = "",
    expected_job_id: str = "",
) -> TimelineSyncAudit:
    """
    Kiểm định đồng bộ thực tế từng câu và từng track so với thời lượng video gốc D.
    - KHÔNG che giấu clip vượt biên (display_extent_ms luôn mở rộng theo clip dài nhất).
    - Cho phép chồng lời có chủ ý giữa các nhân vật KHÁC nhau; chỉ cảnh báo chồng lời cùng nhân vật.
    """
    d_ms = max(0, int(video_duration_ms))
    warnings: list[SyncWarning] = []
    max_extent = d_ms

    if expected_job_id and job_id and job_id != expected_job_id:
        warnings.append(
            SyncWarning(
                warning_id="job_mismatch",
                track_id="PROJECT",
                cue_id=None,
                code="STALE_JOB_MISMATCH",
                severity="error",
                message=f"Dữ liệu thuộc tác vụ cũ ({job_id} != {expected_job_id}).",
            )
        )

    seen_ids: set[int] = set()
    by_speaker: dict[str, list[Segment]] = {}

    for seg in segments:
        max_extent = max(max_extent, seg.end_ms)
        if seg.index in seen_ids:
            warnings.append(
                SyncWarning(
                    warning_id=f"dup_{seg.index}",
                    track_id="SUB",
                    cue_id=seg.index,
                    code="DUPLICATE_ID",
                    severity="error",
                    message=f"Câu #{seg.index} bị trùng ID.",
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )
        seen_ids.add(seg.index)

        if seg.start_ms < 0:
            warnings.append(
                SyncWarning(
                    warning_id=f"neg_{seg.index}",
                    track_id="SUB",
                    cue_id=seg.index,
                    code="INVALID_START",
                    severity="error",
                    message=f"Câu #{seg.index} có thời điểm bắt đầu âm ({seg.start_ms}ms).",
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )
        if seg.end_ms <= seg.start_ms:
            warnings.append(
                SyncWarning(
                    warning_id=f"ord_{seg.index}",
                    track_id="SUB",
                    cue_id=seg.index,
                    code="INVALID_ORDER",
                    severity="error",
                    message=f"Câu #{seg.index} có kết thúc ≤ bắt đầu ({seg.start_ms} → {seg.end_ms}ms).",
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )

        b_err = bounds(seg.start_ms, seg.end_ms, d_ms)
        if b_err:
            ov = seg.end_ms - d_ms
            warnings.append(
                SyncWarning(
                    warning_id=f"sub_ov_{seg.index}",
                    track_id="SUB",
                    cue_id=seg.index,
                    code="BEYOND_VIDEO" if b_err == "Ngoài video" else "OVERFLOW_VIDEO_END",
                    severity="error" if b_err == "Ngoài video" else "warning",
                    message=f"Câu #{seg.index}: {b_err} (+{ov / 1000:.2f}s sau mốc {d_ms / 1000:.1f}s).",
                    overflow_ms=ov,
                    start_ms=seg.start_ms,
                    end_ms=seg.end_ms,
                )
            )

        # Kiểm tra giọng TTS từng câu có vượt thời lượng video D không (tính cả voice_offset_ms)
        if seg.tts_duration_ms > 0:
            vr = voice_range(seg.start_ms + voice_offset_ms, seg.tts_duration_ms, d_ms)
            max_extent = max(max_extent, vr.end)
            if vr.after > 0:
                warnings.append(
                    SyncWarning(
                        warning_id=f"tts_ov_{seg.index}",
                        track_id="DUB",
                        cue_id=seg.index,
                        code="TTS_OVERFLOW_VIDEO",
                        severity="warning",
                        message=f"Giọng lồng câu #{seg.index} còn phát sau cuối video (+{vr.after / 1000:.2f}s).",
                        overflow_ms=vr.after,
                        start_ms=vr.start,
                        end_ms=vr.end,
                    )
                )

        spk = (seg.speaker_id or "NV1").strip()
        by_speaker.setdefault(spk, []).append(seg)

    # Kiểm tra chồng lời CÙNG nhân vật (cho phép chồng lời khác nhân vật có chủ ý)
    for spk, items in by_speaker.items():
        ordered = sorted(items, key=lambda x: (x.start_ms, x.end_ms))
        for prev, curr in zip(ordered, ordered[1:]):
            if curr.start_ms < prev.end_ms:
                ov = prev.end_ms - curr.start_ms
                warnings.append(
                    SyncWarning(
                        warning_id=f"ovl_{prev.index}_{curr.index}",
                        track_id="SUB",
                        cue_id=curr.index,
                        code="SAME_SPEAKER_OVERLAP",
                        severity="warning",
                        message=f"Chồng lời cùng nhân vật {spk}: câu #{prev.index} và #{curr.index} chồng {ov}ms.",
                        overflow_ms=ov,
                        start_ms=curr.start_ms,
                        end_ms=prev.end_ms,
                    )
                )

    # Kiểm tra toàn bộ track giọng lồng đã ghép (nếu có) bằng voice_range
    if dubbed_audio_duration_ms > 0:
        vr_full = voice_range(voice_offset_ms, dubbed_audio_duration_ms, d_ms)
        max_extent = max(max_extent, vr_full.end)
        if vr_full.before > 0:
            warnings.append(
                SyncWarning(
                    warning_id="dub_track_before",
                    track_id="DUB",
                    cue_id=None,
                    code="TTS_BEFORE_START",
                    severity="warning",
                    message=f"Track giọng lồng bị dời âm trước 00:00 ({vr_full.before}ms).",
                    overflow_ms=vr_full.before,
                    start_ms=0,
                    end_ms=vr_full.end,
                )
            )
        if vr_full.after > 0:
            warnings.append(
                SyncWarning(
                    warning_id="dub_track_after",
                    track_id="DUB",
                    cue_id=None,
                    code="TTS_OVERFLOW_VIDEO",
                    severity="warning",
                    message=f"Track giọng lồng ({vr_full.end / 1000:.1f}s) vượt cuối video ({d_ms / 1000:.1f}s) +{vr_full.after / 1000:.2f}s.",
                    overflow_ms=vr_full.after,
                    start_ms=vr_full.start,
                    end_ms=vr_full.end,
                )
            )

    return TimelineSyncAudit(
        video_duration_ms=d_ms,
        display_extent_ms=max(10_000, max_extent),
        voice_offset_ms=int(voice_offset_ms),
        dubbed_audio_duration_ms=max(0, int(dubbed_audio_duration_ms)),
        warnings=warnings,
    )


def apply_voice_offset_to_clips(
    clips: list[tuple[int, Any, int]],
    voice_offset_ms: int,
) -> list[tuple[int, Any, int]]:
    """Áp dụng độ lệch giọng (ms) lên danh sách (start_ms, path, index) cho bộ Render thực tế theo mốc tuyệt đối."""
    off = int(voice_offset_ms)
    if off == 0:
        return list(clips)
    return [(max(0, int(st) + off), path, idx) for st, path, idx in clips]
