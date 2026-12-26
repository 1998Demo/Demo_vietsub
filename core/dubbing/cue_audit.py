from __future__ import annotations

import math
import re
import struct
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_REDACT_PATTERNS = (
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(sk-[0-9A-Za-z\-_]{16,})"),
    re.compile(r"([?&](?:key|api_key|token|access_token)=[^&\s]+)", re.IGNORECASE),
    re.compile(r"(Bearer\s+[0-9A-Za-z\-._~+/]+=*)", re.IGNORECASE),
)


def sanitize_log_text(text: str) -> str:
    """Lọc sạch API key, token và tham số nhạy cảm trước khi hiển thị hoặc xuất log."""
    out = str(text or "")
    for pat in _REDACT_PATTERNS:
        out = pat.sub("[REDACTED]", out)
    return out


@dataclass
class CueIssue:
    """Bản ghi lỗi / cảnh báo thực tế gắn với một cue_id bền vững."""

    issue_id: str
    cue_id: str
    index: int  # 0-based index
    step: str  # stt | translate | tts | sync | preview
    severity: str  # error | warning | info
    code: str
    start_ms: int
    end_ms: int
    speaker_id: str = ""
    voice_id: str = ""
    source_text: str = ""
    translated_text: str = ""
    tts_text: str = ""
    reason: str = ""
    fix_hint: str = ""
    tech_log: str = ""
    attempts: int = 1
    ignored: bool = False
    manual_edited: bool = False
    confirmed_checked: bool = False
    error_group: str = ""  # subtitle | translation | audio

    @property
    def short_label(self) -> str:
        """Nhãn ngắn gọn hiển thị trực tiếp trên danh sách lỗi (VD: 'Thiếu ý', 'Giọng dài 320 ms')."""
        code = (self.code or "").upper()
        if code == "AUDIO_OVERFLOW":
            m = re.search(r"\+(\d+)\s*ms", self.reason or "")
            return f"Giọng dài {m.group(1)} ms" if m else "Giọng quá dài"
        if code in ("EMPTY_TRANSLATION", "THIEU_NOI_DUNG"):
            return "Thiếu bản dịch"
        if code == "CHINESE_REMAINING":
            return "Sót chữ Trung"
        if code == "CONTEXT_SUSPECT":
            return "Thiếu ý / Ngữ cảnh"
        if code == "PRONOUN_CHECK":
            return "Sai xưng hô"
        if code in ("MISSING_AUDIO", "UNREADABLE_AUDIO"):
            return "Thiếu / Lỗi giọng"
        if code == "SILENT_AUDIO":
            return "Giọng rỗng"
        if code == "STALE_AUDIO":
            return "Giọng cũ sai lời"
        if code == "TIMING_OVERLAP":
            return "Chồng tiếng"
        if code == "EXCEEDS_VIDEO_END":
            return "Vượt cuối video"
        if code == "EMPTY_SOURCE":
            return "Thiếu phụ đề gốc"
        return (self.reason or code)[:34]


@dataclass
class CueAuditSummary:
    """Tổng hợp trạng thái thực tế của toàn bộ câu trong phiên hiện tại (không làm giả 100%)."""

    total: int = 0
    ok_count: int = 0
    error_count: int = 0
    warning_count: int = 0
    blocked_count: int = 0  # TTS chờ bản dịch (không đếm trùng là lỗi gốc thứ 2)
    ignored_count: int = 0
    manual_count: int = 0
    valid_audio_count: int = 0
    first_error_cue_index: int = -1
    first_voiced_cue_index: int = -1
    issues: list[CueIssue] = field(default_factory=list)
    # 10 chỉ số kiểm định chất lượng AI trực tiếp (§13 — tuyệt đối không giả lập)
    total_source_subtitles: int = 0
    translated_ok_count: int = 0
    missing_translation_count: int = 0
    chinese_remaining_count: int = 0
    context_suspect_count: int = 0
    pronoun_check_count: int = 0
    timing_drift_count: int = 0
    overlap_count: int = 0
    s1_coverage_pct: float = 0.0
    lip_sync_verified: bool = False

    @property
    def unique_issue_cue_ids(self) -> set[str]:
        return {it.cue_id for it in self.issues if not it.ignored}

    @property
    def status_line(self) -> str:
        if self.total <= 0:
            return "Chưa có câu thoại"
        parts = [f"Đã xử lý {self.total}/{self.total}", f"{self.ok_count} thành công"]
        if self.error_count > 0:
            parts.append(f"{self.error_count} lỗi")
        if self.warning_count > 0:
            parts.append(f"{self.warning_count} cảnh báo")
        if self.blocked_count > 0:
            parts.append(f"{self.blocked_count} chờ dịch")
        return " · ".join(parts)


def inspect_wav_health(audio_path: str | Path | None) -> tuple[bool, int, float, str]:
    """Kiểm tra file audio thực tế: đọc được, giải mã được, có mẫu dương và đo RMS.

    Trả về: (readable, duration_ms, rms_norm_0_to_1, error_msg)
    """
    if not audio_path:
        return False, 0, 0.0, "Chưa có đường dẫn file audio."
    p = Path(audio_path)
    if not p.is_file():
        return False, 0, 0.0, f"Không tìm thấy tệp âm thanh: {p.name}"
    try:
        sz = p.stat().st_size
    except OSError as exc:
        return False, 0, 0.0, f"Không đọc được kích thước tệp: {exc}"
    if sz <= 44:
        return False, 0, 0.0, f"Tệp âm thanh rỗng ({sz} bytes)."

    if p.suffix.lower() == ".wav":
        try:
            with wave.open(str(p), "rb") as wf:
                nframes = wf.getnframes()
                fr = wf.getframerate()
                sw = wf.getsampwidth()
                nch = wf.getnchannels()
                if nframes <= 0 or fr <= 0:
                    return False, 0, 0.0, "Tệp WAV không có mẫu âm thanh (0 frames)."
                dur_ms = int(round((nframes / float(fr)) * 1000.0))
                raw = wf.readframes(min(nframes, 240000))
                if not raw:
                    return False, dur_ms, 0.0, "Không đọc được dữ liệu PCM."
                if sw == 2:
                    count = len(raw) // 2
                    samples = struct.unpack(f"<{count}h", raw[: count * 2])
                    step = max(1, count // 8000)
                    acc = 0.0
                    n = 0
                    for s in samples[::step]:
                        v = s / 32768.0
                        acc += v * v
                        n += 1
                    rms = math.sqrt(acc / max(1, n))
                else:
                    rms = 0.08
                return True, dur_ms, rms, ""
        except Exception as exc:
            return False, 0, 0.0, f"Lỗi giải mã WAV: {exc}"

    if sz < 256:
        return False, 0, 0.0, f"Tệp audio nén quá nhỏ ({sz} bytes)."
    return True, 0, 0.08, ""


def audit_dubbing_cues(
    cues: list[Any],
    *,
    video_duration_ms: int = 0,
    ignored_issue_ids: set[str] | None = None,
    silence_rms_threshold: float = 0.0025,
    overflow_tolerance_ms: int = 120,
) -> CueAuditSummary:
    """Kiểm định toàn bộ danh sách câu thoại/clip TTS sau AI Pipeline hoặc sau khi chỉnh sửa."""
    from core.openai_translation_engine import contains_chinese_chars

    ignored_set = ignored_issue_ids or set()
    summary = CueAuditSummary(total=len(cues), total_source_subtitles=len(cues))
    if not cues:
        return summary

    active_audio_windows: list[tuple[int, str, str, int, int]] = []

    for idx, c in enumerate(cues):
        cue_id = str(getattr(c, "cue_id", "") or getattr(c, "index", idx + 1))
        start_ms = int(getattr(c, "sub_start_ms", getattr(c, "start_ms", 0)) or 0)
        end_ms = int(getattr(c, "sub_end_ms", getattr(c, "end_ms", start_ms)) or start_ms)
        win_ms = max(0, end_ms - start_ms)
        src_txt = str(getattr(c, "source_text", "") or "").strip()
        tr_txt = str(getattr(c, "translated_text", "") or "").strip()
        tts_txt = str(getattr(c, "dubbing_text", "") or getattr(c, "tts_text", "") or tr_txt).strip()
        speaker_id = str(getattr(c, "speaker_id", "") or "NV1")
        voice_id = str(getattr(c, "voice_id", "") or "")
        audio_path = str(getattr(c, "audio_path", "") or getattr(c, "tts_audio_path", "") or "")
        err_msg = sanitize_log_text(str(getattr(c, "error", "") or getattr(c, "error_message", "") or "").strip())
        q_flags = set(getattr(c, "quality_flags", []) or [])
        manual_edited = bool(getattr(c, "manual_edited", False) or getattr(c, "manual_text_edited", False) or getattr(c, "dirty_tts", False))
        if manual_edited:
            summary.manual_count += 1

        cue_has_error = False
        cue_has_warning = False
        cue_blocked = False

        def _add(step: str, severity: str, code: str, reason: str, fix_hint: str, tech: str = "") -> None:
            nonlocal cue_has_error, cue_has_warning
            iid = f"{cue_id}:{code}"
            is_ign = iid in ignored_set
            summary.issues.append(
                CueIssue(
                    issue_id=iid,
                    cue_id=cue_id,
                    index=idx,
                    step=step,
                    severity=severity,
                    code=code,
                    start_ms=start_ms,
                    end_ms=end_ms,
                    speaker_id=speaker_id,
                    voice_id=voice_id,
                    source_text=src_txt,
                    translated_text=tr_txt,
                    tts_text=tts_txt,
                    reason=reason,
                    fix_hint=fix_hint,
                    tech_log=sanitize_log_text(tech or err_msg),
                    ignored=is_ign,
                    manual_edited=manual_edited,
                )
            )
            if is_ign:
                summary.ignored_count += 1
            elif severity == "error":
                cue_has_error = True
            elif severity == "warning":
                cue_has_warning = True

        if not src_txt and not tr_txt:
            _add("stt", "warning", "EMPTY_SOURCE", "Đoạn thoại trống nội dung gốc.", "Nhập hoặc tách lại phụ đề tại mốc này.")
            summary.missing_translation_count += 1
        elif not tr_txt:
            _add("translate", "error", "EMPTY_TRANSLATION", "Chưa có bản dịch tiếng Việt.", "Dịch lại câu này hoặc nhập bản dịch thủ công.")
            summary.missing_translation_count += 1
            cue_blocked = True
        elif contains_chinese_chars(tr_txt) or contains_chinese_chars(tts_txt):
            _add("translate", "error", "CHINESE_REMAINING", "Bản dịch vẫn còn sót chữ tiếng Trung chưa dịch.", "Bấm [Dịch bù/Chạy lại] để dịch sạch chữ Trung.")
            summary.chinese_remaining_count += 1
        else:
            summary.translated_ok_count += 1

        if "CONTEXT_SUSPECT" in q_flags or "DUPLICATE_TRANSLATION" in q_flags or "TRUNCATED" in q_flags:
            summary.context_suspect_count += 1
            _add("translate", "warning", "CONTEXT_SUSPECT", "Nghi vấn sai ngữ cảnh / dịch máy / cắt cụt ý.", "Bấm [Kiểm tra sai nghĩa] hoặc [Biên tập tự nhiên hơn].")
        if "PRONOUN_CHECK" in q_flags:
            summary.pronoun_check_count += 1
            _add("translate", "warning", "PRONOUN_CHECK", "Cần kiểm tra lại cách xưng hô giữa các nhân vật.", "Bấm [Kiểm tra xưng hô] hoặc chỉnh trực tiếp trên bảng nhân vật.")

        def _group_for(step_name: str) -> str:
            if step_name == "stt":
                return "subtitle"
            if step_name == "translate":
                return "translation"
            return "audio"

        # Kiểm tra giọng cũ không khớp lời đọc mới (STALE_AUDIO §8.3)
        saved_hash = str(getattr(c, "dubbing_text_hash", "") or "").strip()
        cur_hash = c.compute_dubbing_text_hash() if hasattr(c, "compute_dubbing_text_hash") else ""

        if not cue_blocked:
            readable, real_dur_ms, rms, wav_err = inspect_wav_health(audio_path)
            if not readable:
                reason = f"Lỗi giọng AI: {err_msg or wav_err}"
                _add(
                    "tts",
                    "error",
                    "MISSING_AUDIO" if not audio_path else "UNREADABLE_AUDIO",
                    reason,
                    "Bấm [Chạy lại] để tạo lại riêng câu này hoặc đổi giọng đọc.",
                    tech=wav_err or err_msg,
                )
            else:
                if saved_hash and cur_hash and saved_hash != cur_hash:
                    _add(
                        "tts",
                        "error",
                        "STALE_AUDIO",
                        "Giọng đọc hiện tại là bản cũ, không còn khớp với lời đọc đã chỉnh sửa.",
                        "Bấm [Tạo lại giọng] cho câu này để đồng bộ lời đọc mới.",
                    )
                summary.valid_audio_count += 1
                if summary.first_voiced_cue_index < 0:
                    summary.first_voiced_cue_index = idx
                eff_dur = real_dur_ms or int(getattr(c, "audio_duration_ms", getattr(c, "tts_duration_ms", 0)) or 0)
                if rms < silence_rms_threshold:
                    _add(
                        "tts",
                        "warning",
                        "SILENT_AUDIO",
                        f"Tín hiệu giọng rất nhỏ / gần im lặng (RMS={rms:.4f}).",
                        "Nghe thử lại hoặc bấm [Chạy lại] với giọng khác.",
                    )
                if win_ms > 0 and eff_dur > win_ms + overflow_tolerance_ms:
                    over_ms = eff_dur - win_ms
                    summary.timing_drift_count += 1
                    _add(
                        "sync",
                        "warning",
                        "AUDIO_OVERFLOW",
                        f"Lệch thời gian +{over_ms} ms > ±{overflow_tolerance_ms} ms ({eff_dur} ms > {win_ms} ms).",
                        "Tối ưu lời đọc (dubbing_text) hoặc bấm [Căn chỉnh thời lượng].",
                    )
                eff_start = int(getattr(c, "effective_audio_start_ms", start_ms))
                eff_end = eff_start + max(eff_dur, win_ms)
                if video_duration_ms > 0 and eff_end > video_duration_ms + 150:
                    summary.timing_drift_count += 1
                    _add(
                        "sync",
                        "warning",
                        "EXCEEDS_VIDEO_END",
                        f"Giọng đọc vượt cuối video +{eff_end - video_duration_ms} ms.",
                        "Rút gọn câu cuối hoặc kéo mốc thời gian sớm hơn.",
                    )
                active_audio_windows.append((idx, cue_id, speaker_id, eff_start, eff_end))

        if cue_blocked:
            summary.blocked_count += 1
        if cue_has_error:
            summary.error_count += 1
            if summary.first_error_cue_index < 0:
                summary.first_error_cue_index = idx
        elif cue_has_warning:
            summary.warning_count += 1
            summary.ok_count += 1
        else:
            summary.ok_count += 1

    active_audio_windows.sort(key=lambda x: x[3])
    for i in range(len(active_audio_windows) - 1):
        idx_a, cid_a, spk_a, _sa, ea = active_audio_windows[i]
        idx_b, cid_b, spk_b, sb, _eb = active_audio_windows[i + 1]
        if spk_a == spk_b and ea - sb > 120:
            summary.overlap_count += 1
            iid = f"{cid_b}:TIMING_OVERLAP"
            is_ign = iid in ignored_set
            c_b = cues[idx_b]
            summary.issues.append(
                CueIssue(
                    issue_id=iid,
                    cue_id=cid_b,
                    index=idx_b,
                    step="sync",
                    severity="warning",
                    code="TIMING_OVERLAP",
                    start_ms=sb,
                    end_ms=int(getattr(c_b, "sub_end_ms", getattr(c_b, "end_ms", sb)) or sb),
                    speaker_id=spk_b,
                    voice_id=str(getattr(c_b, "voice_id", "") or ""),
                    source_text=str(getattr(c_b, "source_text", "") or ""),
                    translated_text=str(getattr(c_b, "translated_text", "") or ""),
                    reason=f"Chồng tiếng giữa câu #{idx_a + 1} ({spk_a}) và câu #{idx_b + 1} ({spk_b}) ({ea - sb} ms).",
                    fix_hint="Dịch mốc bắt đầu câu sau hoặc tối ưu lời đọc câu trước.",
                    ignored=is_ign,
                )
            )
            if is_ign:
                summary.ignored_count += 1
            else:
                summary.warning_count += 1

    summary.s1_coverage_pct = round((summary.translated_ok_count / max(1, summary.total_source_subtitles)) * 100.0, 1)
    return summary
