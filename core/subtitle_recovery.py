from __future__ import annotations

import array
import logging
import math
import re
import subprocess
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.models import Segment
from core.subprocess_utils import no_window_kwargs

logger = logging.getLogger("demo98.subtitle_recovery")

# Các câu thoại ngắn tiếng Trung có ý nghĩa thực tế trong phim — KHÔNG BAO GIỜ tự ý xóa!
MEANINGFUL_SHORT_ZH: frozenset[str] = frozenset({
    "嗯", "啊", "喂", "谁", "滚", "走", "来", "去", "好", "行", "对", "不", "别", "停", "看", "听", "说",
    "站住", "等等", "不许", "怎么", "放开", "闭嘴", "快跑", "小心", "救命", "住手", "住口", "别动",
    "不要", "不行", "可以", "好的", "没事", "是我", "怎么了", "干嘛", "干什么", "什么", "为什么",
    "放手", "过来", "出去", "进来", "起来", "坐下", "快点", "抱歉", "对不起", "谢谢", "真的", "假的",
    "算了", "完了", "够了", "好了", "懂了", "明白", "知道", "是的", "不是", "没有", "有的", "快走",
})

# Các chuỗi ảo giác điển hình của Whisper trên nền nhạc / im lặng (không phải lời thoại nhân vật)
_WHISPER_HALLUCINATION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:请不吝点赞|订阅|转发|打赏|明镜与点点栏目|优优独播剧场|字幕由|字幕制作|感谢收看|谢谢观看)", re.IGNORECASE),
    re.compile(r"^(?:作词|作曲|编曲|演唱|字幕|监制|出品|制作人|配音|后期)[\s：:]*$", re.IGNORECASE),
    re.compile(r"(?:thanks?\s+for\s+watching|please\s+subscribe|subtitles?\s+by|amara\.org)", re.IGNORECASE),
    re.compile(r"^[\s\W_♪♫🎵🎶]+$"),
)


def is_meaningful_short_utterance(text: str) -> bool:
    """Xác định câu thoại ngắn nhưng có ý nghĩa hội thoại thật (cấm lọc bỏ theo thời lượng < 1s)."""
    cleaned = re.sub(r"[\s，。！？、,.!?…~～「」『』\"'()（）]+", "", (text or "").strip())
    if not cleaned:
        return False
    if cleaned in MEANINGFUL_SHORT_ZH:
        return True
    # Bất kỳ từ tiếng Trung hoặc từ có chữ cái nào (không phải thuần ký tự rác/âm nhạc)
    if re.search(r"[\u4e00-\u9fffA-Za-zÀ-ỹ]", cleaned):
        return True
    return False


def is_whisper_noise_hallucination(text: str, no_speech_prob: float = 0.0, avg_logprob: float = 0.0) -> bool:
    """Phân biệt rõ tiếng thở/nhạc nền/ảo giác Whisper với lời thoại ngắn có nghĩa."""
    raw = (text or "").strip()
    if not raw:
        return True
    for pat in _WHISPER_HALLUCINATION_PATTERNS:
        if pat.search(raw):
            return True
    # Bảo toàn câu thoại ngắn có nghĩa (trừ khi xác suất không có tiếng nói cực cao > 0.90)
    if is_meaningful_short_utterance(raw):
        if no_speech_prob > 0.90 and avg_logprob < -1.15:
            return True
        return False
    return no_speech_prob > 0.78 and avg_logprob < -0.95


@dataclass
class SpeechGap:
    """Khoảng thời gian có năng lượng tiếng nói thực tế trên audio nhưng chưa có phụ đề."""

    start_ms: int
    end_ms: int
    rms_norm: float
    reason: str = "uncovered_speech"


@dataclass
class SourceCoverageReport:
    """Báo cáo kiểm tra nguồn đầu vào trước khi gửi OpenAI API (§3.1)."""

    video_duration_ms: int = 0
    initial_segment_count: int = 0
    final_segment_count: int = 0
    asr_count: int = 0
    ocr_count: int = 0
    embedded_count: int = 0
    suspected_gap_count: int = 0
    recovered_vad_count: int = 0
    recovered_ocr_count: int = 0
    manual_check_count: int = 0
    short_cues_preserved: int = 0
    uncovered_gaps: list[SpeechGap] = field(default_factory=list)
    ocr_cross_checked: bool = False
    notes: list[str] = field(default_factory=list)

    @property
    def recovered_total(self) -> int:
        return int(self.recovered_vad_count) + int(self.recovered_ocr_count)

    def to_dict(self) -> dict[str, Any]:
        return {
            "video_duration_ms": self.video_duration_ms,
            "initial_segment_count": self.initial_segment_count,
            "final_segment_count": self.final_segment_count,
            "asr_count": self.asr_count,
            "ocr_count": self.ocr_count,
            "embedded_count": self.embedded_count,
            "suspected_gap_count": self.suspected_gap_count,
            "recovered_vad_count": self.recovered_vad_count,
            "recovered_ocr_count": self.recovered_ocr_count,
            "recovered_total": self.recovered_total,
            "manual_check_count": self.manual_check_count,
            "short_cues_preserved": self.short_cues_preserved,
            "uncovered_gap_count": len(self.uncovered_gaps),
            "ocr_cross_checked": self.ocr_cross_checked,
            "notes": list(self.notes),
        }


def detect_uncovered_speech_gaps(
    wav_16k_path: Path,
    segments: list[Segment],
    video_duration_ms: int = 0,
    *,
    min_gap_ms: int = 650,
    window_ms: int = 100,
    speech_rms_ratio: float = 1.65,
    min_abs_rms: float = 0.015,
) -> list[SpeechGap]:
    """Quét năng lượng VAD trên WAV 16kHz để tìm mọi khoảng có tiếng nói nhưng bị sót phụ đề (kể cả cuối video)."""
    p = Path(wav_16k_path)
    if not p.is_file() or p.stat().st_size <= 44:
        return []
    try:
        with wave.open(str(p), "rb") as wf:
            fr = wf.getframerate()
            sw = wf.getsampwidth()
            nch = wf.getnchannels()
            nframes = wf.getnframes()
            if fr <= 0 or sw != 2 or nframes <= 0:
                return []
            raw = wf.readframes(nframes)
    except Exception:
        return []

    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - (len(raw) % 2)])
    if nch > 1:
        samples = samples[::nch]
    total_ms = max(video_duration_ms, int(round((len(samples) / float(fr)) * 1000.0)))
    if total_ms <= 0:
        return []

    win_samples = max(1, int(round(fr * (window_ms / 1000.0))))
    rms_frames: list[float] = []
    for off in range(0, len(samples), win_samples):
        chunk = samples[off : off + win_samples]
        if not chunk:
            continue
        acc = 0.0
        for s in chunk:
            v = s / 32768.0
            acc += v * v
        rms_frames.append(math.sqrt(acc / len(chunk)))

    if not rms_frames:
        return []

    # Ước lượng sàn nhiễu (percentile 20%) để thích ứng từng phim có nhạc nền to hay nhỏ
    sorted_rms = sorted(rms_frames)
    noise_floor = sorted_rms[max(0, int(len(sorted_rms) * 0.20))]
    speech_thresh = max(min_abs_rms, noise_floor * speech_rms_ratio)

    # Đánh dấu các cửa sổ đã được phụ đề hiện có che phủ (mở rộng ±180ms biên)
    n_win = len(rms_frames)
    covered = [False] * n_win
    for seg in segments:
        s0 = max(0, int((seg.start_ms - 180) // window_ms))
        s1 = min(n_win, int(math.ceil((seg.end_ms + 180) / float(window_ms))))
        for k in range(s0, s1):
            covered[k] = True

    # Gom các cửa sổ chưa có phụ đề nhưng có tín hiệu lời nói rõ rệt
    gaps: list[SpeechGap] = []
    cur_start: int | None = None
    cur_rms_sum = 0.0
    cur_cnt = 0
    silent_bridge = 0

    for idx in range(n_win):
        is_uncov_speech = (not covered[idx]) and (rms_frames[idx] >= speech_thresh)
        if is_uncov_speech:
            if cur_start is None:
                cur_start = idx
                cur_rms_sum = 0.0
                cur_cnt = 0
            cur_rms_sum += rms_frames[idx]
            cur_cnt += 1
            silent_bridge = 0
        elif cur_start is not None:
            # Cho phép cầu nối khoảng nghỉ ngắn <= 300ms bên trong cùng một lượt thoại chưa có phụ đề
            if (not covered[idx]) and silent_bridge < 3:
                silent_bridge += 1
            else:
                end_idx = idx - silent_bridge
                dur_ms = (end_idx - cur_start) * window_ms
                if dur_ms >= min_gap_ms and cur_cnt >= 3:
                    gaps.append(
                        SpeechGap(
                            start_ms=max(0, cur_start * window_ms - 120),
                            end_ms=min(total_ms, end_idx * window_ms + 180),
                            rms_norm=round(cur_rms_sum / max(1, cur_cnt), 4),
                        )
                    )
                cur_start = None
                silent_bridge = 0

    if cur_start is not None:
        end_idx = n_win - silent_bridge
        dur_ms = (end_idx - cur_start) * window_ms
        if dur_ms >= min_gap_ms and cur_cnt >= 3:
            gaps.append(
                SpeechGap(
                    start_ms=max(0, cur_start * window_ms - 120),
                    end_ms=min(total_ms, end_idx * window_ms + 180),
                    rms_norm=round(cur_rms_sum / max(1, cur_cnt), 4),
                )
            )
    return gaps


def slice_wav_segment(src_wav: Path, dst_wav: Path, start_ms: int, end_ms: int) -> bool:
    """Cắt nhanh đoạn WAV PCM 16-bit bằng Python stdlib (không cần gọi tiến trình phụ)."""
    try:
        with wave.open(str(src_wav), "rb") as wf:
            params = wf.getparams()
            fr = wf.getframerate()
            f0 = max(0, int(round((start_ms / 1000.0) * fr)))
            f1 = min(wf.getnframes(), int(round((end_ms / 1000.0) * fr)))
            if f1 <= f0 + int(fr * 0.15):
                return False
            wf.setpos(f0)
            raw = wf.readframes(f1 - f0)
        dst_wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(dst_wav), "wb") as out_wf:
            out_wf.setparams(params)
            out_wf.writeframes(raw)
        return dst_wav.is_file() and dst_wav.stat().st_size > 128
    except Exception:
        return False


def recover_missing_speech_with_whisper(
    whisper_model: Any,
    wav_16k_path: Path,
    existing_segments: list[Segment],
    gaps: list[SpeechGap],
    *,
    language: str | None = None,
    control: Any | None = None,
) -> list[Segment]:
    """Chạy lượt ASR bổ sung không bị cắt VAD gắt trên các khoảng audio có tiếng nói bị sót."""
    if not gaps or whisper_model is None:
        return []
    recovered: list[Segment] = []
    with tempfile.TemporaryDirectory(prefix="dm_vad_gap_") as tmpdir:
        tmp_root = Path(tmpdir)
        for gi, gap in enumerate(gaps):
            if control is not None:
                control.check_point()
            clip_wav = tmp_root / f"gap_{gi:03d}.wav"
            if not slice_wav_segment(wav_16k_path, clip_wav, gap.start_ms, gap.end_ms):
                continue
            try:
                seg_iter, _info = whisper_model.transcribe(
                    str(clip_wav),
                    language=language,
                    vad_filter=False,
                    beam_size=5,
                    condition_on_previous_text=False,
                    no_speech_threshold=0.80,
                    compression_ratio_threshold=2.4,
                    log_prob_threshold=-1.25,
                )
            except TypeError:
                try:
                    seg_iter, _info = whisper_model.transcribe(str(clip_wav), language=language, vad_filter=False)
                except Exception:
                    continue
            except Exception as exc:
                logger.debug("Gap #%d ASR recovery skipped: %s", gi, exc)
                continue

            gap_raw: list[tuple[int, int, str, float, float]] = []
            for item in seg_iter:
                txt = str(getattr(item, "text", "") or "").strip()
                no_sp = float(getattr(item, "no_speech_prob", 0.0) or 0.0)
                avg_lp = float(getattr(item, "avg_logprob", 0.0) or 0.0)
                if not txt or is_whisper_noise_hallucination(txt, no_sp, avg_lp):
                    continue
                s_ms = gap.start_ms + max(0, int(round(float(getattr(item, "start", 0.0)) * 1000.0)))
                e_ms = min(gap.end_ms, gap.start_ms + max(150, int(round(float(getattr(item, "end", 0.0)) * 1000.0))))
                if e_ms <= s_ms + 120:
                    e_ms = min(gap.end_ms, s_ms + 450)
                if e_ms <= s_ms + 120:
                    continue
                gap_raw.append((s_ms, e_ms, txt, no_sp, avg_lp))

            # Loại bỏ vòng lặp ảo giác Whisper trên nhạc nền bên trong khoảng gap (vd: lặp >= 3 lần cùng một câu)
            k = 0
            while k < len(gap_raw):
                s_ms, e_ms, txt, no_sp, avg_lp = gap_raw[k]
                norm_k = "".join(ch for ch in txt.lower() if ch.isalnum())
                m = k + 1
                while m < len(gap_raw) and norm_k and "".join(ch for ch in gap_raw[m][2].lower() if ch.isalnum()) == norm_k:
                    m += 1
                if (m - k) >= 3:
                    k = m
                    continue
                # Tránh trùng thời điểm với câu đã có hoặc câu vừa khôi phục từ khoảng gap khác
                overlap_any = any(
                    min(e_ms, ex.end_ms) - max(s_ms, ex.start_ms) > max(120, int((e_ms - s_ms) * 0.45))
                    for ex in (*existing_segments, *recovered)
                )
                if not overlap_any:
                    # Cắt mép nhẹ nếu giao với biên của câu kế tiếp để không tạo chồng tiếng ngoài ý muốn
                    for ex in (*existing_segments, *recovered):
                        if s_ms < ex.start_ms < e_ms:
                            e_ms = max(s_ms + 180, ex.start_ms - 40)
                        elif ex.start_ms <= s_ms < ex.end_ms:
                            s_ms = min(e_ms - 180, ex.end_ms + 40)
                    if e_ms - s_ms >= 180:
                        recovered.append(
                            Segment(
                                index=0,
                                start_ms=s_ms,
                                end_ms=e_ms,
                                speaker_id="NV1",
                                source_text=txt,
                                ass_meta={"source_method": "vad_gap_recovery"},
                            )
                        )
                k += 1

    # Lọc vòng lặp ảo giác nhạc nền xuyên qua các khoảng gap liền kề (>= 3 câu giống hệt liên tiếp, độ dài >= 3 ký tự, không phải lời gọi ngắn như 喂/站住)
    recovered.sort(key=lambda s: (s.start_ms, s.end_ms))
    cleaned: list[Segment] = []
    idx = 0
    while idx < len(recovered):
        norm_i = "".join(ch for ch in recovered[idx].source_text.lower() if ch.isalnum())
        j = idx + 1
        while (
            j < len(recovered)
            and norm_i
            and "".join(ch for ch in recovered[j].source_text.lower() if ch.isalnum()) == norm_i
            and (recovered[j].start_ms - recovered[j - 1].end_ms) <= 4000
        ):
            j += 1
        if (j - idx) >= 3 and len(norm_i) >= 3 and not is_meaningful_short_utterance(recovered[idx].source_text):
            idx = j
            continue
        cleaned.extend(recovered[idx:j])
        idx = j
    return cleaned


def recover_onscreen_subtitles_ocr(
    video_path: Path,
    gaps: list[SpeechGap],
    *,
    ffmpeg_path: str = "ffmpeg",
    roi_y_min: float = 0.58,
    roi_y_max: float = 0.96,
) -> list[Segment]:
    """Đối chiếu khung hình bằng RapidOCR (nếu đã cài) trong các khoảng trống có tiếng nói nhưng ASR chưa bắt được."""
    if not gaps or not Path(video_path).is_file():
        return []
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
    except Exception:
        return []

    try:
        ocr = RapidOCR()
    except Exception:
        return []

    recovered: list[Segment] = []
    with tempfile.TemporaryDirectory(prefix="dm_ocr_gap_") as tmpdir:
        tmp_root = Path(tmpdir)
        for gi, gap in enumerate(gaps[:18]):
            mid_sec = max(0.05, ((gap.start_ms + gap.end_ms) / 2.0) / 1000.0)
            frame_jpg = tmp_root / f"frame_{gi:03d}.jpg"
            proc = subprocess.run(
                [
                    ffmpeg_path,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-ss",
                    f"{mid_sec:.3f}",
                    "-i",
                    str(video_path),
                    "-frames:v",
                    "1",
                    "-q:v",
                    "3",
                    str(frame_jpg),
                ],
                capture_output=True,
                check=False,
                timeout=8,
                **no_window_kwargs(),
            )
            if proc.returncode != 0 or not frame_jpg.is_file():
                continue
            try:
                from PIL import Image

                with Image.open(frame_jpg) as im:
                    w, h = im.size
                    crop = im.crop((0, int(h * roi_y_min), w, int(h * roi_y_max)))
                    crop_path = tmp_root / f"crop_{gi:03d}.jpg"
                    crop.save(crop_path)
                res, _ = ocr(str(crop_path))
                if not res:
                    continue
                texts = [str(row[1]).strip() for row in res if len(row) >= 3 and float(row[2]) >= 0.65 and str(row[1]).strip()]
                joined = " ".join(texts).strip()
                if joined and is_meaningful_short_utterance(joined) and not is_whisper_noise_hallucination(joined):
                    recovered.append(
                        Segment(
                            index=0,
                            start_ms=gap.start_ms,
                            end_ms=gap.end_ms,
                            speaker_id="NV1",
                            source_text=joined,
                            source_method="ocr",
                            confidence=0.82,
                            ass_meta={"source_method": "ocr_gap_recovery"},
                        )
                    )
            except Exception:
                continue
    return recovered


def rescan_single_time_window(
    whisper_model: Any,
    wav_16k_path: Path,
    existing_segments: list[Segment],
    *,
    start_ms: int,
    end_ms: int,
    pad_ms: int = 400,
    language: str | None = None,
    video_path: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
) -> list[Segment]:
    """Quét lại đúng 1 vùng thời gian nghi bỏ sót / lỗi (Công đoạn 06 — không quét lại toàn bộ video)."""
    win_s = max(0, int(start_ms) - int(pad_ms))
    win_e = max(win_s + 500, int(end_ms) + int(pad_ms))
    gap = SpeechGap(start_ms=win_s, end_ms=win_e, rms_norm=0.5, reason="targeted_rescan")
    found = recover_missing_speech_with_whisper(
        whisper_model,
        wav_16k_path,
        existing_segments,
        [gap],
        language=language,
    )
    if not found and video_path is not None and Path(video_path).is_file():
        found = recover_onscreen_subtitles_ocr(video_path, [gap], ffmpeg_path=ffmpeg_path)
    return found


def merge_and_reindex_segments(
    base_segments: list[Segment],
    extra_segments: list[Segment],
    video_duration_ms: int = 0,
) -> list[Segment]:
    """Hợp nhất các câu phụ đề khôi phục theo mốc thời gian, không tự ý xóa câu ngắn hay câu lặp khác thời điểm."""
    merged = list(base_segments) + list(extra_segments)
    merged.sort(key=lambda s: (int(s.start_ms), int(s.end_ms)))
    out: list[Segment] = []
    for seg in merged:
        s_ms = max(0, int(seg.start_ms))
        e_ms = max(s_ms + 140, int(seg.end_ms))
        if video_duration_ms > 0:
            if s_ms >= video_duration_ms - 60:
                continue
            e_ms = min(video_duration_ms, e_ms)
            if e_ms <= s_ms + 100:
                continue
        seg.start_ms = s_ms
        seg.end_ms = e_ms
        seg.index = len(out) + 1
        # Giữ cue_id ổn định nếu đã có ID thật từ DB, chỉ cấp mới nếu chưa có
        if not seg.cue_id or seg.cue_id.startswith("cue_idx_"):
            seg.cue_id = f"cue_idx_{seg.index:05d}"
        out.append(seg)
    return out
