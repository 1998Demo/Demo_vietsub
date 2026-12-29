"""TunVN • Unified Audio Health Check, Fast PCM Waveform Peaks, Speaker Voice Mapping & Export Audio Verification.

Shared by:
  - TTS Inference & Validation (voice_studio.py, local_tts_hub.py, tts_diagnostics.py)
  - Track A1 Commit & Fast Waveform (studio.py)
  - A1 Right-Click Context Menu Audition & Health Check (timeline_context.py)
  - Post-Export MP4 Audio Stream Verification (studio_core.py, export_engine.py)
"""
from dataclasses import dataclass, asdict
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import threading
import wave

import numpy as np


SPEAKER_VOICE_MAP_PATH = Path.home() / '.dm_editor' / 'speaker_voice_map.json'
_CACHE_WRITE_LOCKS: dict[str, threading.Lock] = {}
_CACHE_MAP_LOCK = threading.Lock()


def get_cache_file_lock(key: str) -> threading.Lock:
    """Per-key lock preventing two worker threads from writing the same cache file concurrently (§07)."""
    with _CACHE_MAP_LOCK:
        lk = _CACHE_WRITE_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _CACHE_WRITE_LOCKS[key] = lk
        return lk


def atomic_copy_to_cache(src: Path, dst: Path, key: str = '') -> Path:
    """Atomic write to cache using a temp file + os.replace() under per-key lock (§07)."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    lk = get_cache_file_lock(key or str(dst))
    with lk:
        tmp = dst.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
        try:
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    return dst


@dataclass
class AudioHealthReport:
    ok: bool
    path: str
    sample_rate: int = 0
    channels: int = 0
    sample_width: int = 0
    frames: int = 0
    duration_ms: int = 0
    peak: float = 0.0
    rms: float = 0.0
    speech_ratio: float = 0.0
    clipped_ratio: float = 0.0
    has_nan_inf: bool = False
    error_code: str = ''
    error_msg: str = ''

    def summary_vi(self) -> str:
        if not self.ok:
            return f'LỖI ({self.error_code}): {self.error_msg}'
        peak_db = 20.0 * math.log10(max(1e-6, self.peak))
        rms_db = 20.0 * math.log10(max(1e-6, self.rms))
        return (
            f'Hợp lệ • {self.sample_rate} Hz • {self.channels}ch • {self.duration_ms} ms\n'
            f'Peak: {peak_db:.1f} dBFS • RMS: {rms_db:.1f} dBFS • Tỷ lệ tiếng nói: {self.speech_ratio*100:.0f}%'
        )


@dataclass
class AudioResult:
    """Standardized output contract across all TTS model adapters (§04)."""
    subtitle_id: str
    speaker_id: str
    provider_id: str
    model_id: str
    model_version: str
    voice_id: str
    sample_rate: int
    channels: int
    samples: int
    duration_ms: int
    output_path: str
    validation_status: str
    error_message: str = ''


def check_wav_health(wav_path, min_dur_ms: int = 40, min_peak: float = 0.004, min_rms: float = 0.0008, require_signal: bool = True) -> AudioHealthReport:
    """Comprehensive WAV Health Check (§03):
    Verifies existence, RIFF header, SR/channels/frames, duration, NaN/Inf, silence (RMS + Peak), and severe clipping.
    Thresholds are tuned gently so short/quiet Vietnamese words are never falsely rejected."""
    p = Path(wav_path)
    if not p.is_file():
        return AudioHealthReport(False, str(p), error_code='EMPTY_AUDIO', error_msg='Tệp WAV không tồn tại')
    if p.stat().st_size < 64:
        return AudioHealthReport(False, str(p), error_code='INVALID_AUDIO', error_msg='Tệp WAV bị hỏng hoặc quá nhỏ (<64B)')
    try:
        with wave.open(str(p), 'rb') as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nf = wf.getnframes()
            comp = wf.getcomptype()
            if comp != 'NONE' or sr < 8000 or sr > 192000 or ch not in (1, 2) or sw not in (2, 4):
                return AudioHealthReport(
                    False, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=nf,
                    error_code='INVALID_AUDIO', error_msg=f'Header WAV không hợp lệ ({sr}Hz, {ch}ch, {sw*8}bit)',
                )
            if nf <= 0:
                return AudioHealthReport(
                    False, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=0,
                    error_code='EMPTY_AUDIO', error_msg='Tệp WAV có 0 sample',
                )
            dur_ms = int(round(nf * 1000.0 / sr))
            if dur_ms < min_dur_ms:
                return AudioHealthReport(
                    False, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=nf, duration_ms=dur_ms,
                    error_code='EMPTY_AUDIO', error_msg=f'Thời lượng quá ngắn ({dur_ms} ms)',
                )
            # Read up to 60s for signal analysis
            raw = wf.readframes(min(nf, sr * 60))
    except Exception as exc:
        return AudioHealthReport(False, str(p), error_code='INVALID_AUDIO', error_msg=f'Không đọc được WAV: {exc}')

    if not raw:
        return AudioHealthReport(False, str(p), error_code='EMPTY_AUDIO', error_msg='Không có dữ liệu PCM')

    if sw == 2:
        arr = np.frombuffer(raw[:len(raw) - (len(raw) % 2)], dtype='<i2').astype(np.float32) / 32768.0
    else:
        arr = np.frombuffer(raw[:len(raw) - (len(raw) % 4)], dtype='<i4').astype(np.float32) / 2147483648.0

    if arr.size == 0:
        return AudioHealthReport(False, str(p), error_code='EMPTY_AUDIO', error_msg='Mảng sample rỗng')

    has_nan_inf = bool(not np.all(np.isfinite(arr)))
    if has_nan_inf:
        return AudioHealthReport(
            False, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=nf, duration_ms=dur_ms,
            has_nan_inf=True, error_code='INVALID_AUDIO', error_msg='Âm thanh chứa giá trị NaN/Infinity',
        )

    abs_a = np.abs(arr)
    peak = float(np.max(abs_a))
    rms = float(np.sqrt(np.mean(arr * arr)))
    clipped_ratio = float(np.mean(abs_a >= 0.995))

    # Windowed speech activity ratio (25ms windows)
    mono = arr.reshape(-1, ch).mean(axis=1) if ch > 1 else arr
    win = max(1, int(sr * 0.025))
    n_win = mono.size // win
    if n_win > 0:
        w_rms = np.sqrt(np.mean(mono[:n_win * win].reshape(n_win, win) ** 2, axis=1))
        speech_ratio = float(np.mean(w_rms > 0.008))
    else:
        speech_ratio = 1.0 if rms > min_rms else 0.0

    if require_signal and peak < min_peak and rms < min_rms:
        return AudioHealthReport(
            False, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=nf, duration_ms=dur_ms,
            peak=peak, rms=rms, speech_ratio=speech_ratio, clipped_ratio=clipped_ratio,
            error_code='EMPTY_AUDIO', error_msg=f'Âm thanh im lặng hoàn toàn (peak={peak:.5f}, rms={rms:.5f})',
        )
    if clipped_ratio > 0.25:
        return AudioHealthReport(
            False, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=nf, duration_ms=dur_ms,
            peak=peak, rms=rms, speech_ratio=speech_ratio, clipped_ratio=clipped_ratio,
            error_code='INVALID_AUDIO', error_msg=f'Âm thanh bị rè / clipping nghiêm trọng ({clipped_ratio*100:.1f}%)',
        )
    return AudioHealthReport(
        True, str(p), sample_rate=sr, channels=ch, sample_width=sw, frames=nf, duration_ms=dur_ms,
        peak=peak, rms=rms, speech_ratio=speech_ratio, clipped_ratio=clipped_ratio,
    )


def compute_wav_peaks_fast(wav_path, target_rate: int = 400) -> list | None:
    """Pure-NumPy fast waveform peaks extractor (<0.5ms per WAV, ZERO FFmpeg subprocesses! §17).
    Returns list of 0..127 ints matching studio.py's waveform renderer, or None if not a PCM WAV."""
    p = Path(wav_path)
    if not p.is_file() or p.suffix.lower() != '.wav':
        return None
    try:
        with wave.open(str(p), 'rb') as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            sr = wf.getframerate()
            nf = wf.getnframes()
            if wf.getcomptype() != 'NONE' or sr <= 0 or nf <= 0 or sw != 2:
                return None
            raw = wf.readframes(nf)
        arr = np.frombuffer(raw[:len(raw) - (len(raw) % 2)], dtype='<i2')
        if ch > 1:
            arr = arr[: (arr.size // ch) * ch].reshape(-1, ch).mean(axis=1)
        abs_a = np.abs(arr.astype(np.float32)) / 32768.0
        n_bins = max(1, int(round(nf * target_rate / float(sr))))
        step = max(1, abs_a.size // n_bins)
        usable = (abs_a.size // step) * step
        if usable <= 0:
            return [int(min(127, float(np.max(abs_a)) * 512.0))]
        peaks = np.max(abs_a[:usable].reshape(-1, step), axis=1)
        scaled = np.clip(peaks * 480.0, 0, 127).astype(np.int32)
        return scaled.tolist()
    except Exception:
        return None


def check_exported_mp4_audio(mp4_path, require_signal: bool = True) -> AudioHealthReport:
    """Post-Export Audio Stream Verification (§20):
    Uses ffprobe + ffmpeg PCM probe to verify exported MP4 actually contains non-silent audio."""
    p = Path(mp4_path)
    if not p.is_file() or p.stat().st_size < 512:
        return AudioHealthReport(False, str(p), error_code='INVALID_AUDIO', error_msg='File MP4 không tồn tại hoặc rỗng')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        pr = subprocess.run(
            ['ffprobe', '-v', 'error', '-select_streams', 'a:0',
             '-show_entries', 'stream=codec_name,sample_rate,channels,duration', '-of', 'json', str(p)],
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=15, creationflags=flags,
        )
        info = json.loads(pr.stdout or '{}')
        streams = info.get('streams') or []
        if not streams:
            return AudioHealthReport(False, str(p), error_code='EMPTY_AUDIO', error_msg='Video xuất không có luồng âm thanh (audio stream)')
        s0 = streams[0]
        sr = int(s0.get('sample_rate') or 0)
        ch = int(s0.get('channels') or 0)
        dur_ms = int(round(float(s0.get('duration') or 0) * 1000))
        # Decode up to 20s to PCM16 and measure real peak/RMS
        raw = subprocess.check_output(
            ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(p), '-t', '20',
             '-vn', '-ac', '1', '-ar', '16000', '-f', 's16le', 'pipe:1'],
            timeout=20, creationflags=flags,
        )
        if len(raw) < 32:
            return AudioHealthReport(False, str(p), sample_rate=sr, channels=ch, duration_ms=dur_ms,
                                     error_code='EMPTY_AUDIO', error_msg='Luồng âm thanh MP4 không giải mã được PCM')
        arr = np.frombuffer(raw[:len(raw) - (len(raw) % 2)], dtype='<i2').astype(np.float32) / 32768.0
        peak = float(np.max(np.abs(arr)))
        rms = float(np.sqrt(np.mean(arr * arr)))
        if require_signal and peak < 0.004 and rms < 0.0008:
            return AudioHealthReport(False, str(p), sample_rate=sr, channels=ch, duration_ms=dur_ms,
                                     peak=peak, rms=rms, error_code='EMPTY_AUDIO',
                                     error_msg='Luồng âm thanh trong MP4 xuất bị im lặng hoàn toàn')
        return AudioHealthReport(True, str(p), sample_rate=sr, channels=ch, frames=arr.size, duration_ms=dur_ms, peak=peak, rms=rms)
    except Exception as exc:
        return AudioHealthReport(False, str(p), error_code='FFMPEG_ERROR', error_msg=f'Lỗi kiểm tra âm thanh MP4: {exc}')


# ── PERSISTENT SPEAKER VOICE MAPPING (§05) ───────────────────────────────────
class SpeakerVoiceRegistry:
    """Strict per-character Speaker Voice Mapping (stored per-project in m['speaker_voices']).
    Never alternates male/female by line index; once locked, preserves exact voice per character."""

    def __init__(self, project_meta: dict = None):
        self._m = project_meta if isinstance(project_meta, dict) else {}
        if 'speaker_voices' not in self._m or not isinstance(self._m.get('speaker_voices'), dict):
            self._m['speaker_voices'] = {}

    def get(self, speaker_id: str) -> dict | None:
        sid = str(speaker_id or '').strip()
        if not sid:
            return None
        return self._m['speaker_voices'].get(sid)

    def set_mapping(self, speaker_id: str, voice_id: str, provider: str = '', model: str = '',
                    gender: str = 'unknown', preset: str = '', speed: float = 1.0,
                    pitch: float = 0.0, volume: int = 100, locked: bool = True, name: str = '') -> dict:
        sid = str(speaker_id or 'NV01').strip()
        rec = {
            'character_id': sid,
            'character_name': name or sid,
            'speaker_id': sid,
            'gender': gender,
            'provider_id': provider,
            'model_id': model,
            'voice_id': voice_id,
            'voice_preset': preset,
            'speed': float(speed),
            'pitch': float(pitch),
            'volume': int(volume),
            'locked': bool(locked),
        }
        self._m['speaker_voices'][sid] = rec
        return rec

    def resolve_voice_for_cue(self, cue: dict, default_voice: str, dual_voice: bool = False,
                              voice_male: str = '', voice_female: str = '', inferred_gender: str = 'unknown') -> tuple[str, str]:
        """Return (voice_id, gender) deterministically for a cue:
        1. Explicit per-cue voice_id (if user manually assigned on this clip)
        2. Locked SpeakerVoiceRegistry entry for cue['role'] / cue['speaker_id']
        3. Fallback to configured default / dual_voice ONLY if speaker is not yet locked, then lock it!"""
        if cue.get('voice_locked') and cue.get('voice_id'):
            return str(cue['voice_id']), str(cue.get('gender') or inferred_gender)
        sid = str(cue.get('speaker_id') or cue.get('role') or 'NV1').strip()
        rec = self.get(sid)
        if rec and rec.get('voice_id'):
            return str(rec['voice_id']), str(rec.get('gender') or inferred_gender)
        # First time seeing this speaker: pick deterministic voice and lock it for this project!
        if dual_voice and inferred_gender in ('male', 'female'):
            chosen = voice_male if inferred_gender == 'male' else voice_female
        else:
            chosen = default_voice
        self.set_mapping(sid, chosen, gender=inferred_gender, locked=True)
        return chosen, inferred_gender


def compute_non_overlapping_window(cues: list, idx: int, safety_gap_ms: int = 40) -> tuple[int, int]:
    """Compute (target_ms, available_ms) for cue at index `idx` (§08):
    - target_ms = cue_end - cue_start
    - available_ms = next_start - cur_start - safety_gap_ms (when next cue starts after current cue)
    Never steals time from a genuinely overlapping simultaneous dialogue cue."""
    c = cues[idx]
    cur_a = int(c.get('a', 0))
    cur_b = max(cur_a + 120, int(c.get('b', cur_a + 500)))
    target_ms = cur_b - cur_a
    if idx + 1 < len(cues):
        nxt_a = int(cues[idx + 1].get('a', cur_b))
        if nxt_a > cur_a + 120:
            avail = max(120, nxt_a - cur_a - int(safety_gap_ms))
            return target_ms, avail
    return target_ms, target_ms + 350
