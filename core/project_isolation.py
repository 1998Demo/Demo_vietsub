from __future__ import annotations

import array
import hashlib
import math
import subprocess
import uuid
import wave
from dataclasses import dataclass
from pathlib import Path

from core.subprocess_utils import no_window_kwargs


def compute_source_fingerprint(path: str | Path) -> str:
    """Tính SHA-256 fingerprint từ dung lượng + 64KB đầu/giữa/cuối nội dung file.

    Đảm bảo 2 video trùng tên file nhưng khác nội dung LUÔN có fingerprint và video_id khác nhau.
    """
    p = Path(path)
    if not p.exists() or not p.is_file():
        return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:24]

    st = p.stat()
    size = st.st_size
    h = hashlib.sha256()
    h.update(str(size).encode("ascii"))
    chunk_sz = 65536
    with p.open("rb") as fh:
        # Đầu file
        h.update(fh.read(chunk_sz))
        # Giữa file
        if size > chunk_sz * 2:
            fh.seek(max(0, (size // 2) - (chunk_sz // 2)))
            h.update(fh.read(chunk_sz))
        # Cuối file
        if size > chunk_sz:
            fh.seek(max(0, size - chunk_sz))
            h.update(fh.read(chunk_sz))
    return h.hexdigest()[:24]


def make_fingerprinted_video_id(video_path: str | Path | None, fallback: str = "no_video") -> str:
    """Tạo Video ID duy nhất gắn chặt với Source Fingerprint nội dung (không dùng tên file đơn thuần)."""
    if not video_path:
        return fallback
    p = Path(video_path)
    stem = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in p.stem[:20]) or "vid"
    fp = compute_source_fingerprint(p)
    return f"{stem}_{fp[:16]}"


def new_job_id() -> str:
    """Tạo Job ID duy nhất cho mỗi phiên xử lý để kết quả tác vụ cũ không bao giờ ghi đè dự án mới."""
    return uuid.uuid4().hex[:12]


@dataclass
class ProjectWorkspace:
    """Thư mục làm việc cô lập hoàn toàn theo (project_id, video_id, job_id)."""

    project_id: int
    video_id: str
    source_fingerprint: str
    job_id: str
    root_dir: Path
    subtitle_dir: Path
    translation_dir: Path
    audio_dir: Path
    cache_dir: Path
    render_dir: Path

    @classmethod
    def create(
        cls,
        export_base_dir: Path,
        project_id: int,
        video_path: Path | None,
        job_id: str | None = None,
    ) -> ProjectWorkspace:
        fp = compute_source_fingerprint(video_path) if video_path else hashlib.sha256(f"proj_{project_id}".encode()).hexdigest()[:24]
        vid = make_fingerprinted_video_id(video_path, fallback=f"proj_{project_id}")
        jid = job_id or new_job_id()

        root = export_base_dir / f"p{int(project_id)}_{vid}"
        sub_d = root / "subtitle"
        tr_d = root / "translation"
        aud_d = root / "audio" / f"job_{jid}"
        cache_d = root / "cache"
        ren_d = root / "render"
        for d in (sub_d, tr_d, aud_d, cache_d, ren_d):
            d.mkdir(parents=True, exist_ok=True)
        return cls(
            project_id=int(project_id),
            video_id=vid,
            source_fingerprint=fp,
            job_id=jid,
            root_dir=root,
            subtitle_dir=sub_d,
            translation_dir=tr_d,
            audio_dir=aud_d,
            cache_dir=cache_d,
            render_dir=ren_d,
        )


@dataclass
class AudioValidationResult:
    """Kết quả kiểm định tín hiệu âm thanh thực tế (RMS / Peak / Duration)."""

    valid: bool
    exists: bool
    size_bytes: int
    duration_sec: float
    rms_db: float
    peak_db: float
    is_silent: bool
    reason: str = ""


def validate_audio_signal(audio_path: str | Path, ffmpeg_path: str = "ffmpeg") -> AudioValidationResult:
    """Kiểm tra file âm thanh thực tế: tồn tại, giải mã được, có thời lượng và có tín hiệu (không im lặng)."""
    p = Path(audio_path)
    if not p.exists() or not p.is_file():
        return AudioValidationResult(False, False, 0, 0.0, -120.0, -120.0, True, "File âm thanh không tồn tại.")

    size = p.stat().st_size
    if size < 64:
        return AudioValidationResult(False, True, size, 0.0, -120.0, -120.0, True, "File âm thanh rỗng hoặc quá nhỏ.")

    pcm_bytes = b""
    sample_rate = 16000
    channels = 1

    if p.suffix.lower() == ".wav":
        try:
            with wave.open(str(p), "rb") as wf:
                sample_rate = wf.getframerate() or 16000
                channels = wf.getnchannels() or 1
                sw = wf.getsampwidth()
                if sw == 2:
                    pcm_bytes = wf.readframes(wf.getnframes())
        except Exception:
            pcm_bytes = b""

    if not pcm_bytes:
        # Giải mã bất kỳ định dạng (MP3/WAV/AAC/M4A/OGG) về PCM s16le 16kHz mono bằng FFmpeg
        cmd = [
            ffmpeg_path,
            "-v",
            "error",
            "-i",
            str(p),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "s16le",
            "pipe:1",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=20, **no_window_kwargs())
            if proc.returncode != 0 or not proc.stdout:
                err = proc.stderr.decode("utf-8", errors="replace").strip()[:160]
                return AudioValidationResult(False, True, size, 0.0, -120.0, -120.0, True, f"Không giải mã được audio: {err}")
            pcm_bytes = proc.stdout
            sample_rate = 16000
            channels = 1
        except Exception as exc:
            return AudioValidationResult(False, True, size, 0.0, -120.0, -120.0, True, f"Lỗi FFmpeg kiểm tra audio: {exc}")

    n_samples = len(pcm_bytes) // 2
    if n_samples == 0:
        return AudioValidationResult(False, True, size, 0.0, -120.0, -120.0, True, "Không có mẫu âm thanh PCM.")

    dur_sec = n_samples / float(max(1, sample_rate * channels))
    samples = array.array("h")
    samples.frombytes(pcm_bytes[: n_samples * 2])

    # Tính RMS & Peak nhanh (lấy mẫu đều nếu file quá dài > 500k mẫu)
    step = max(1, len(samples) // 250000)
    sum_sq = 0.0
    peak = 0
    cnt = 0
    for idx in range(0, len(samples), step):
        v = abs(samples[idx])
        if v > peak:
            peak = v
        nf = v / 32768.0
        sum_sq += nf * nf
        cnt += 1

    rms = math.sqrt(sum_sq / max(1, cnt))
    peak_norm = peak / 32768.0
    rms_db = 20.0 * math.log10(rms) if rms > 1e-9 else -120.0
    peak_db = 20.0 * math.log10(peak_norm) if peak_norm > 1e-9 else -120.0

    is_silent = (peak_norm < 0.002) or (rms_db < -62.0)
    if dur_sec < 0.04:
        return AudioValidationResult(False, True, size, dur_sec, rms_db, peak_db, True, f"Thời lượng quá ngắn ({dur_sec:.3f}s).")
    if is_silent:
        return AudioValidationResult(
            False, True, size, dur_sec, round(rms_db, 1), round(peak_db, 1), True,
            f"Âm thanh im lặng bất thường (RMS={rms_db:.1f} dB, Peak={peak_db:.1f} dB).",
        )
    return AudioValidationResult(
        True, True, size, round(dur_sec, 3), round(rms_db, 1), round(peak_db, 1), False, "Hợp lệ"
    )
