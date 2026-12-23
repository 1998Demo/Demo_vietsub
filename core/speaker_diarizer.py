from __future__ import annotations

import array
import math
import subprocess
from dataclasses import dataclass
from pathlib import Path

from core.models import Segment
from core.subprocess_utils import no_window_kwargs


@dataclass
class SpeakerAssignmentReport:
    """Báo cáo phân vai nhân vật theo đặc trưng âm thanh gốc."""

    speaker_count: int
    speaker_line_counts: dict[str, int]
    overlap_indices: list[int]
    low_confidence_indices: list[int]
    speaker_genders: dict[str, str]  # NV1 -> "Nam" | "Nữ"


def _estimate_pitch_and_zcr(samples: array.array, sr: int = 16000) -> tuple[float, float, float]:
    """Ước lượng tần số cơ bản F0 (Hz), Zero-Crossing Rate và năng lượng RMS cho 1 đoạn thoại."""
    n = len(samples)
    if n < 400:
        return 0.0, 0.0, 0.0

    # Chỉ lấy tối đa 2 giây ở giữa đoạn thoại để nhanh & ổn định
    max_n = min(n, sr * 2)
    off = (n - max_n) // 2
    seg = samples[off : off + max_n]

    sum_sq = 0.0
    zc = 0
    prev = seg[0]
    for v in seg:
        nf = v / 32768.0
        sum_sq += nf * nf
        if (v >= 0 and prev < 0) or (v < 0 and prev >= 0):
            zc += 1
        prev = v
    rms = math.sqrt(sum_sq / max(1, len(seg)))
    zcr = zc / max(1, len(seg))
    if rms < 0.004:
        return 0.0, zcr, rms

    # Autocorrelation trên khung 1024 mẫu có năng lượng lớn nhất để tìm F0 trong dải giọng người [75Hz..340Hz]
    frame_len = min(1024, len(seg))
    best_pos = 0
    best_e = -1.0
    for pos in range(0, max(1, len(seg) - frame_len), 512):
        e = sum(abs(seg[pos + k]) for k in range(0, frame_len, 8))
        if e > best_e:
            best_e = e
            best_pos = pos
    frame = [seg[best_pos + k] / 32768.0 for k in range(frame_len)]
    min_lag = max(20, sr // 340)  # ~47
    max_lag = min(frame_len // 2, sr // 75)  # ~213

    best_lag = 0
    best_corr = 0.0
    for lag in range(min_lag, max_lag):
        corr = 0.0
        limit = frame_len - lag
        for k in range(0, limit, 2):
            corr += frame[k] * frame[k + lag]
        if corr > best_corr:
            best_corr = corr
            best_lag = lag

    f0 = (sr / float(best_lag)) if best_lag > 0 else 0.0
    return f0, zcr, rms


def diarize_segments_from_audio(
    media_path: Path | None,
    segments: list[Segment],
    max_speakers: int = 4,
    ffmpeg_path: str = "ffmpeg",
) -> SpeakerAssignmentReport:
    """Phân tách người nói theo đặc trưng âm thanh gốc (F0 + ZCR + Energy) — KHÔNG gán mò theo thứ tự dòng.

    - Giữ ổn định Speaker ID xuyên suốt video (NV1, NV2, NV3...).
    - Phát hiện thoại chồng lấn (overlap) và câu độ tin cậy thấp để người dùng chỉnh thủ công nếu muốn.
    """
    if not segments:
        return SpeakerAssignmentReport(0, {}, [], [], {})

    # 1. Phát hiện lời thoại chồng lấn theo timestamp
    overlaps: list[int] = []
    for i in range(1, len(segments)):
        if segments[i].start_ms < segments[i - 1].end_ms - 80:
            overlaps.append(segments[i].index)

    # 2. Trích PCM 16kHz mono từ media gốc
    pcm_all: array.array | None = None
    sr = 16000
    if media_path and Path(media_path).is_file():
        cmd = [
            ffmpeg_path, "-v", "error", "-i", str(media_path),
            "-vn", "-ac", "1", "-ar", str(sr), "-f", "s16le", "pipe:1",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=45, **no_window_kwargs())
            if proc.returncode == 0 and len(proc.stdout) >= 640:
                arr = array.array("h")
                n_s = len(proc.stdout) // 2
                arr.frombytes(proc.stdout[: n_s * 2])
                pcm_all = arr
        except Exception:
            pcm_all = None

    if pcm_all is None or len(pcm_all) < 800:
        # Không có audio gốc -> giữ nguyên speaker_id hiện có (mặc định NV1), không gán ngẫu nhiên
        counts: dict[str, int] = {}
        for s in segments:
            sid = s.speaker_id or "NV1"
            s.speaker_id = sid
            counts[sid] = counts.get(sid, 0) + 1
        return SpeakerAssignmentReport(len(counts), counts, overlaps, [s.index for s in segments], {k: "Nữ" for k in counts})

    # 3. Trích đặc trưng giọng cho từng câu
    feats: list[tuple[float, float, float]] = []
    valid_f0s: list[float] = []
    low_conf: list[int] = []
    for s in segments:
        i0 = max(0, int((s.start_ms / 1000.0) * sr))
        i1 = min(len(pcm_all), int((max(s.end_ms, s.start_ms + 250) / 1000.0) * sr))
        f0, zcr, rms = _estimate_pitch_and_zcr(pcm_all[i0:i1], sr=sr)
        feats.append((f0, zcr, rms))
        if 75.0 <= f0 <= 340.0 and rms >= 0.008:
            valid_f0s.append(f0)
        else:
            low_conf.append(s.index)

    if len(valid_f0s) < 2:
        for s in segments:
            s.speaker_id = "NV1"
        return SpeakerAssignmentReport(1, {"NV1": len(segments)}, overlaps, low_conf, {"NV1": "Nữ"})

    # 4. Gom cụm ổn định theo F0 (phân tách Nam < 165Hz vs Nữ >= 165Hz và các cụm con cách nhau >= 32Hz)
    sorted_f0 = sorted(valid_f0s)
    f0_span = sorted_f0[-1] - sorted_f0[0]
    if f0_span < 28.0:
        # Chỉ có 1 giọng nói xuyên suốt video -> 100% gán NV1 (không bị nhảy giọng linh tinh!)
        gender = "Nam" if (sum(valid_f0s) / len(valid_f0s)) < 165.0 else "Nữ"
        for s in segments:
            s.speaker_id = "NV1"
        return SpeakerAssignmentReport(1, {"NV1": len(segments)}, overlaps, low_conf, {"NV1": gender})

    # Khởi tạo tâm cụm theo phân vị thực tế (2 đến max_speakers)
    k = min(max(2, int(round(f0_span / 45.0)) + 1), max_speakers, len(valid_f0s))
    centroids = [sorted_f0[int((i + 0.5) * len(sorted_f0) / k)] for i in range(k)]

    # 1D K-means (10 vòng) trên F0
    for _ in range(10):
        buckets: list[list[float]] = [[] for _ in range(k)]
        for f in valid_f0s:
            bi = min(range(k), key=lambda ci: abs(f - centroids[ci]))
            buckets[bi].append(f)
        for ci in range(k):
            if buckets[ci]:
                centroids[ci] = sum(buckets[ci]) / len(buckets[ci])

    # Loại cụm trùng nhau quá gần (< 22Hz)
    merged_centroids: list[float] = []
    for c in sorted(centroids):
        if not merged_centroids or abs(c - merged_centroids[-1]) >= 22.0:
            merged_centroids.append(c)

    counts = {}
    genders: dict[str, str] = {}
    last_sid = "NV1"
    for s, (f0, _zcr, rms) in zip(segments, feats):
        if 75.0 <= f0 <= 340.0 and rms >= 0.008:
            ci = min(range(len(merged_centroids)), key=lambda idx: abs(f0 - merged_centroids[idx]))
            sid = f"NV{ci + 1}"
            # Nếu gần ranh giới giữa 2 cụm -> đánh dấu low confidence
            if len(merged_centroids) >= 2:
                dists = sorted(abs(f0 - mc) for mc in merged_centroids)
                if dists[1] - dists[0] < 8.0 and s.index not in low_conf:
                    low_conf.append(s.index)
            last_sid = sid
        else:
            sid = last_sid
        s.speaker_id = sid
        counts[sid] = counts.get(sid, 0) + 1
        c_idx = int(sid[2:]) - 1
        genders[sid] = "Nam" if merged_centroids[c_idx] < 165.0 else "Nữ"

    return SpeakerAssignmentReport(
        speaker_count=len(counts),
        speaker_line_counts=counts,
        overlap_indices=overlaps,
        low_confidence_indices=low_conf,
        speaker_genders=genders,
    )
