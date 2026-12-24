from __future__ import annotations

import copy
import json
import math
import re
import struct
import subprocess
import tempfile
import time
import uuid
import wave
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.models import SynthesisOptions
from core.subprocess_utils import no_window_kwargs

# ==============================================================================
# 1. 12 PRESET GIỌNG ĐỌC AI THỰC TẾ (THAY ĐỔI THÔNG SỐ THẬT CỦA BACKEND)
# ==============================================================================
@dataclass
class VoiceStudioPreset:
    id: str
    name: str
    speed: float = 1.0
    pitch_semitones: float = 0.0
    volume_db: float = 0.0
    pause_ms: int = 250
    emotion: str = "neutral"
    description: str = ""
    is_default: bool = False
    is_builtin: bool = True


BUILTIN_VOICE_PRESETS: tuple[VoiceStudioPreset, ...] = (
    VoiceStudioPreset("natural", "01. Giọng tự nhiên", 1.00, 0.0, 0.0, 260, "neutral", "Cân bằng tự nhiên cho mọi nội dung.", True, True),
    VoiceStudioPreset("movie_narration", "02. Thuyết minh phim", 1.04, -0.5, 1.0, 220, "serious", "Trầm ấm, rõ chữ, bám nhịp phim.", False, True),
    VoiceStudioPreset("movie_review", "03. Review phim", 1.12, 0.5, 1.5, 180, "energetic", "Nhịp nhanh gọn, cuốn hút kiểu Reviewer.", False, True),
    VoiceStudioPreset("storytelling", "04. Kể chuyện", 0.94, -0.8, 0.0, 380, "calm", "Chậm rãi, nhiều khoảng nghỉ truyền cảm.", False, True),
    VoiceStudioPreset("news", "05. Đọc tin tức", 1.06, 0.0, 1.0, 200, "formal", "Rõ ràng, dứt khoát, chuẩn phát thanh.", False, True),
    VoiceStudioPreset("commercial", "06. Quảng cáo", 1.10, 1.2, 2.0, 160, "excited", "Tươi sáng, nhấn nhá mạnh mẽ.", False, True),
    VoiceStudioPreset("podcast", "07. Podcast", 0.98, -0.3, 0.5, 320, "warm", "Gần gũi, đối thoại tự nhiên.", False, True),
    VoiceStudioPreset("education", "08. Giáo dục", 0.96, 0.0, 0.5, 300, "clear", "Chậm vừa phải, dễ tiếp thu.", False, True),
    VoiceStudioPreset("dialogue", "09. Hội thoại", 1.02, 0.3, 0.0, 210, "conversational", "Linh hoạt cho lời thoại nhân vật.", False, True),
    VoiceStudioPreset("soft_emotion", "10. Cảm xúc nhẹ nhàng", 0.90, -1.0, -0.5, 420, "gentle", "Dịu dàng, sâu lắng.", False, True),
    VoiceStudioPreset("energetic", "11. Năng động", 1.15, 1.0, 1.5, 150, "cheerful", "Sôi nổi cho TikTok, Reels, Shorts.", False, True),
    VoiceStudioPreset("custom", "12. Tùy chỉnh", 1.00, 0.0, 0.0, 250, "neutral", "Tự tinh chỉnh toàn bộ thông số.", False, True),
)


class VoicePresetManager:
    """Quản lý 12 Preset giọng đọc AI + preset cá nhân (lưu bền vững tại data/voice_presets.json)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path or (Path("data") / "voice_presets.json"))
        self._presets: list[VoiceStudioPreset] = []
        self.reload()

    def reload(self) -> None:
        if self.path.is_file():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                self._presets = [VoiceStudioPreset(**item) for item in raw if isinstance(item, dict)]
                if self._presets:
                    return
            except Exception:
                pass
        self._presets = [copy.deepcopy(p) for p in BUILTIN_VOICE_PRESETS]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps([asdict(p) for p in self._presets], ensure_ascii=False, indent=2), encoding="utf-8")

    def list_presets(self) -> list[VoiceStudioPreset]:
        return list(self._presets)

    def get(self, preset_id: str) -> VoiceStudioPreset | None:
        return next((p for p in self._presets if p.id == preset_id), None)

    def save_custom_preset(self, preset: VoiceStudioPreset) -> VoiceStudioPreset:
        if preset.is_default:
            for p in self._presets:
                p.is_default = False
        for i, p in enumerate(self._presets):
            if p.id == preset.id:
                self._presets[i] = preset
                self.save()
                return preset
        self._presets.append(preset)
        self.save()
        return preset

    def duplicate(self, preset_id: str) -> VoiceStudioPreset | None:
        src = self.get(preset_id)
        if src is None:
            return None
        dup = copy.deepcopy(src)
        dup.id = f"user_{uuid.uuid4().hex[:8]}"
        dup.name = f"{src.name} (Bản sao)"
        dup.is_default = False
        dup.is_builtin = False
        self._presets.append(dup)
        self.save()
        return dup

    def reset_defaults(self) -> list[VoiceStudioPreset]:
        user_items = [p for p in self._presets if not p.is_builtin]
        self._presets = [copy.deepcopy(p) for p in BUILTIN_VOICE_PRESETS] + user_items
        self.save()
        return list(self._presets)


# ==============================================================================
# 2. CHUẨN HÓA VĂN BẢN TIẾNG VIỆT CHO TTS (SỐ · NGÀY THÁNG · TIỀN TỆ · SĐT)
# ==============================================================================
_DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b")
_VND_RE = re.compile(r"\b(\d[\d.,]*)\s*(?:đ|₫|vnđ|vnd)\b", re.IGNORECASE)
_USD_RE = re.compile(r"\$\s*(\d[\d.,]*)\b")
_PCT_RE = re.compile(r"\b(\d+(?:[.,]\d+)?)\s*%")
_PHONE_RE = re.compile(r"\b(0\d{9,10})\b")


def normalize_vietnamese_tts_text(
    text: str,
    *,
    pronunciation_dict: dict[str, str] | None = None,
) -> str:
    """Chuẩn hóa ngày tháng, tiền tệ, phần trăm, SĐT & từ điển phát âm tiếng Việt (không đổi ý nghĩa gốc)."""
    out = (text or "").strip()
    if not out:
        return ""
    out = _DATE_RE.sub(lambda m: f"ngày {int(m.group(1))} tháng {int(m.group(2))} năm {m.group(3)}", out)
    out = _VND_RE.sub(lambda m: f"{m.group(1)} đồng", out)
    out = _USD_RE.sub(lambda m: f"{m.group(1)} đô la", out)
    out = _PCT_RE.sub(lambda m: f"{m.group(1)} phần trăm", out)
    out = _PHONE_RE.sub(lambda m: " ".join(list(m.group(1))), out)
    if pronunciation_dict:
        for src_w, dst_w in pronunciation_dict.items():
            if src_w and dst_w:
                out = re.sub(re.escape(src_w), dst_w, out, flags=re.IGNORECASE)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return out


def compute_text_stats(text: str, speed: float = 1.0) -> dict[str, Any]:
    clean = (text or "").strip()
    chars = len(clean)
    words = len(re.findall(r"\S+", clean))
    sentences = len([s for s in re.split(r"[.!?\n。！？]+", clean) if s.strip()])
    # Tốc độ đọc tiếng Việt trung bình ~165 từ/phút ở 1.0x
    est_sec = round((words / max(1.0, 2.75 * max(0.5, speed))), 1) if words > 0 else 0.0
    return {"chars": chars, "words": words, "sentences": sentences, "est_duration_sec": est_sec}


# ==============================================================================
# 3. PHÂN TÍCH CHẤT LƯỢNG GIỌNG MẪU (CLONE GIỌNG) & KIỂM ĐỊNH FILE TTS CHỐNG MẤT TIẾNG
# ==============================================================================
@dataclass
class VoiceSampleAnalysis:
    source_path: str
    extracted_wav_path: str
    total_duration_sec: float
    speech_duration_sec: float
    rms_dbfs: float
    peak_dbfs: float
    clipping_ratio: float
    silence_ratio: float
    quality_code: str  # "good" | "usable" | "needs_improvement" | "insufficient"
    quality_label: str  # "Chất lượng tốt" | "Có thể sử dụng" | "Cần cải thiện" | "Không đủ dữ liệu"
    recommendations: list[str] = field(default_factory=list)


def _decode_to_pcm16_mono(media_path: Path, out_wav: Path, ffmpeg_path: str) -> None:
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(
        [ffmpeg_path, "-y", "-i", str(media_path), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(out_wav)],
        capture_output=True,
        text=True,
        check=False,
        **no_window_kwargs(),
    )
    if proc.returncode != 0 or not out_wav.is_file() or out_wav.stat().st_size <= 44:
        raise RuntimeError(f"Không giải mã được âm thanh từ {media_path.name}: {(proc.stderr or '')[-300:]}")


def _measure_wav_pcm16(wav_path: Path) -> tuple[float, float, float, float, float, float]:
    """Đo thực tế trên PCM16: (total_sec, speech_sec, rms_dbfs, peak_dbfs, clipping_ratio, silence_ratio)."""
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if n_frames == 0 or not raw:
        return 0.0, 0.0, -120.0, -120.0, 0.0, 1.0

    count = len(raw) // 2
    samples = struct.unpack(f"<{count}h", raw[: count * 2])
    total_sec = count / max(1, sr)

    sum_sq = 0.0
    peak = 0
    clipped = 0
    win = max(1, int(sr * 0.05))  # khung 50ms
    speech_wins = 0
    total_wins = 0

    for i in range(0, count, win):
        chunk = samples[i : i + win]
        if not chunk:
            continue
        w_sq = 0.0
        for v in chunk:
            av = abs(v)
            if av > peak:
                peak = av
            if av >= 32400:
                clipped += 1
            fv = v / 32768.0
            w_sq += fv * fv
        sum_sq += w_sq
        w_rms = math.sqrt(w_sq / len(chunk))
        total_wins += 1
        if w_rms > 0.012:  # > -38 dBFS coi là có tín hiệu giọng nói
            speech_wins += 1

    rms = math.sqrt(sum_sq / max(1, count))
    rms_db = 20.0 * math.log10(max(1e-7, rms))
    peak_db = 20.0 * math.log10(max(1e-7, peak / 32768.0))
    clip_ratio = clipped / max(1, count)
    silence_ratio = 1.0 - (speech_wins / max(1, total_wins))
    speech_sec = total_sec * (1.0 - silence_ratio)
    return round(total_sec, 2), round(speech_sec, 2), round(rms_db, 1), round(peak_db, 1), round(clip_ratio, 4), round(silence_ratio, 3)


def analyze_voice_sample(
    media_path: Path,
    *,
    audio_engine: AudioEngine | None = None,
    work_dir: Path | None = None,
) -> VoiceSampleAnalysis:
    """Phân tích chất lượng thực tế file giọng mẫu (hỗ trợ cả audio & video MP4/MOV/MKV tự trích audio)."""
    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"Không tìm thấy file giọng mẫu: {src}")
    ae = audio_engine or AudioEngine()
    ff = str(ae._resolve_ffmpeg() or "ffmpeg")
    out_dir = Path(work_dir) if work_dir else Path(tempfile.gettempdir()) / "demo98_voice_samples"
    wav_path = out_dir / f"{src.stem}_{uuid.uuid4().hex[:6]}_16k.wav"
    _decode_to_pcm16_mono(src, wav_path, ff)

    tot_s, sp_s, rms_db, peak_db, clip_r, sil_r = _measure_wav_pcm16(wav_path)
    recs: list[str] = []

    if sp_s < 2.0 or rms_db < -48.0:
        code, lbl = "insufficient", "Không đủ dữ liệu"
        recs.append("Thời lượng tiếng nói quá ngắn (< 2 giây) hoặc âm lượng quá nhỏ/im lặng.")
    else:
        if clip_r > 0.01:
            recs.append(f"Phát hiện vỡ tiếng (clipping {clip_r * 100:.1f}%) — nên giảm âm lượng đầu vào.")
        if rms_db < -30.0:
            recs.append(f"Âm lượng hơi nhỏ ({rms_db:.1f} dBFS) — nên bật Chuẩn hóa (Normalize).")
        if sil_r > 0.55:
            recs.append(f"Nhiều khoảng lặng ({sil_r * 100:.0f}%) — nên bật Loại bỏ khoảng lặng.")
        if sp_s < 6.0:
            recs.append("Giọng mẫu ngắn (< 6s) — nên dùng mẫu 8–30 giây rõ lời để Clone ổn định nhất.")

        if not recs and sp_s >= 6.0 and rms_db >= -26.0 and clip_r <= 0.005:
            code, lbl = "good", "Chất lượng tốt"
            recs.append("Giọng mẫu rõ nét, mức âm lượng chuẩn, đủ điều kiện Clone giọng AI.")
        elif clip_r > 0.03 or sp_s < 3.5:
            code, lbl = "needs_improvement", "Cần cải thiện"
        else:
            code, lbl = "usable", "Có thể sử dụng"

    return VoiceSampleAnalysis(
        source_path=str(src),
        extracted_wav_path=str(wav_path),
        total_duration_sec=tot_s,
        speech_duration_sec=sp_s,
        rms_dbfs=rms_db,
        peak_dbfs=peak_db,
        clipping_ratio=clip_r,
        silence_ratio=sil_r,
        quality_code=code,
        quality_label=lbl,
        recommendations=recs,
    )


@dataclass
class TTSValidationResult:
    valid: bool
    file_path: str
    job_id: str
    segment_id: int
    duration_sec: float
    rms_dbfs: float
    peak_dbfs: float
    reason: str


def validate_tts_audio_file(
    audio_path: Path,
    *,
    job_id: str = "",
    segment_id: int = 0,
    audio_engine: AudioEngine | None = None,
) -> TTSValidationResult:
    """Kiểm định nghiêm ngặt từng file TTS: tồn tại, giải mã được, thời lượng > 0.05s, KHÔNG im lặng toàn bộ."""
    p = Path(audio_path)
    if not p.is_file() or p.stat().st_size < 128:
        return TTSValidationResult(False, str(p), job_id, segment_id, 0.0, -120.0, -120.0, "File TTS không tồn tại hoặc bị rỗng.")
    ae = audio_engine or AudioEngine()
    ff = str(ae._resolve_ffmpeg() or "ffmpeg")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        tmp_wav = Path(td) / "check.wav"
        try:
            _decode_to_pcm16_mono(p, tmp_wav, ff)
            tot_s, _sp_s, rms_db, peak_db, _clip, _sil = _measure_wav_pcm16(tmp_wav)
        except Exception as exc:
            return TTSValidationResult(False, str(p), job_id, segment_id, 0.0, -120.0, -120.0, f"Không giải mã được audio: {exc}")

    if tot_s < 0.05:
        return TTSValidationResult(False, str(p), job_id, segment_id, tot_s, rms_db, peak_db, "Thời lượng âm thanh quá ngắn (< 50ms).")
    if rms_db < -55.0 or peak_db < -45.0:
        return TTSValidationResult(False, str(p), job_id, segment_id, tot_s, rms_db, peak_db, f"File TTS im lặng toàn bộ (RMS={rms_db:.1f} dBFS).")
    return TTSValidationResult(True, str(p), job_id, segment_id, tot_s, rms_db, peak_db, "Âm thanh TTS hợp lệ.")


# ==============================================================================
# 4. XỬ LÝ HẬU KỲ KHÔNG PHÁ HỦY & XUẤT ÂM THANH (WAV / MP3 / FLAC / AAC / M4A)
# ==============================================================================
def export_processed_audio_ffmpeg(
    input_audio: Path,
    output_path: Path,
    *,
    audio_engine: AudioEngine | None = None,
    fmt: str = "wav",  # wav | mp3 | flac | aac | m4a
    sample_rate: int = 48000,
    bitrate: str = "192k",
    trim_start_sec: float = 0.0,
    trim_end_sec: float = 0.0,
    fade_in_sec: float = 0.0,
    fade_out_sec: float = 0.0,
    denoise: bool = False,
    remove_silence: bool = False,
    normalize_lufs: bool = True,
    speed: float = 1.0,
) -> Path:
    """Xử lý hậu kỳ không phá hủy file nguồn & xuất chuẩn 48kHz (-16 LUFS / -1 dBTP khi bật Normalize)."""
    src = Path(input_audio)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == out.resolve():
        raise ValueError("Không được ghi đè trực tiếp lên file âm thanh nguồn.")

    ae = audio_engine or AudioEngine()
    ff = str(ae._resolve_ffmpeg() or "ffmpeg")

    filters: list[str] = []
    if trim_start_sec > 0 or trim_end_sec > trim_start_sec:
        tr = f"atrim=start={trim_start_sec:.3f}"
        if trim_end_sec > trim_start_sec:
            tr += f":end={trim_end_sec:.3f}"
        filters.append(f"{tr},asetpts=PTS-STARTPTS")
    if denoise:
        filters.append("afftdn=nf=-25")
    if remove_silence:
        filters.append("silenceremove=start_periods=1:start_threshold=-42dB:stop_periods=-1:stop_duration=0.45:stop_threshold=-42dB")
    if abs(speed - 1.0) > 0.01:
        sp = max(0.5, min(2.0, float(speed)))
        filters.append(f"atempo={sp:.3f}")
    if fade_in_sec > 0.01:
        filters.append(f"afade=t=in:st=0:d={fade_in_sec:.2f}")
    if fade_out_sec > 0.01:
        filters.append("areverse")
        filters.append(f"afade=t=in:st=0:d={fade_out_sec:.2f}")
        filters.append("areverse")
    if normalize_lufs:
        filters.append("loudnorm=I=-16:TP=-1.0:LRA=11")
    filters.append(f"aresample={int(sample_rate)}")
    if fmt.lower().lstrip(".") == "flac":
        filters.append("asetnsamples=n=4096:p=0")

    ext = fmt.lower().lstrip(".")
    codec_map = {
        "wav": ["-c:a", "pcm_s16le"],
        "mp3": ["-c:a", "libmp3lame", "-b:a", bitrate],
        "flac": ["-c:a", "flac", "-sample_fmt", "s16"],
        "aac": ["-c:a", "aac", "-b:a", bitrate],
        "m4a": ["-c:a", "aac", "-b:a", bitrate],
    }
    codec_args = codec_map.get(ext, ["-c:a", "pcm_s16le"])

    cmd = [ffmpeg := ff, "-y", "-i", str(src)]
    if filters:
        cmd.extend(["-af", ",".join(filters)])
    cmd.extend(["-ar", str(int(sample_rate)), *codec_args, str(out)])

    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 128:
        raise RuntimeError(f"Xuất âm thanh thất bại: {(proc.stderr or '')[-400:]}")
    return out


# ==============================================================================
# 5. BENCHMARK AI THỰC TẾ (ĐO LATENCY · RTF · AUDIO VALIDITY — KHÔNG ĐIỂM GIẢ)
# ==============================================================================
def run_audio_ai_benchmark(
    tts_provider: Any,
    voice_id: str,
    *,
    sample_text: str = "Xin chào, đây là bài kiểm tra hiệu suất tạo giọng tiếng Việt của Demo98 VietSub.",
    audio_engine: AudioEngine | None = None,
) -> dict[str, Any]:
    """Đo hiệu suất thực tế của backend TTS: thời gian tạo, thời lượng audio, RTF, RMS/Peak (KHÔNG chấm điểm cảm tính giả)."""
    ae = audio_engine or AudioEngine()
    t0 = time.perf_counter()
    raw_bytes, ext = tts_provider.synthesize(sample_text, voice_id, SynthesisOptions(speed=1.0))
    gen_sec = max(0.001, time.perf_counter() - t0)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        fp = Path(td) / f"bench{ext}"
        fp.write_bytes(raw_bytes)
        vr = validate_tts_audio_file(fp, job_id="benchmark", segment_id=1, audio_engine=ae)

    rtf = round(gen_sec / max(0.05, vr.duration_sec), 3) if vr.duration_sec > 0 else 0.0
    return {
        "valid": vr.valid,
        "latency_ms": round(gen_sec * 1000.0, 1),
        "audio_duration_sec": vr.duration_sec,
        "rtf": rtf,
        "rms_dbfs": vr.rms_dbfs,
        "peak_dbfs": vr.peak_dbfs,
        "reason": vr.reason,
        "subjective_note": "Độ tự nhiên & dấu thanh cần nghe kiểm định trực tiếp bằng tai thật (không tự chấm điểm giả).",
    }
