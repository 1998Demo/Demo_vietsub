"""TunVN • TTS Diagnostics, Error Classification, Two-Tier Cache, Edge-Trim & VRAM Release (§01, §06–§11)."""
from array import array
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import wave

import crash_logger

# §01 — 14 standardized per-cue error codes
ERROR_CODES = (
    'INVALID_TEXT',
    'EMPTY_TEXT',
    'INVALID_VOICE',
    'MODEL_NOT_FOUND',
    'MODEL_LOAD_FAILED',
    'NETWORK_TIMEOUT',
    'RATE_LIMIT',
    'GPU_OUT_OF_MEMORY',
    'INVALID_AUDIO',
    'EMPTY_AUDIO',
    'DURATION_OVERFLOW',
    'FFMPEG_ERROR',
    'CACHE_CORRUPTED',
    'WORKER_CRASH',
)

# Non-recoverable errors that MUST NOT be retried blindly (§07)
NON_RETRYABLE_CODES = frozenset({
    'EMPTY_TEXT', 'INVALID_TEXT', 'INVALID_VOICE', 'MODEL_NOT_FOUND',
    'MODEL_LOAD_FAILED', 'GPU_OUT_OF_MEMORY', 'RATE_LIMIT',
})

# §07 — 7 standardized per-cue lifecycle states
CUE_STATES = ('PENDING', 'PROCESSING', 'SUCCESS', 'CACHED', 'WARNING', 'FAILED', 'CANCELLED')

CACHE_ROOT = Path.home() / '.dm_editor' / 'tts_cache'
RAW_CACHE_DIR = CACHE_ROOT / 'raw'
TIMED_CACHE_DIR = CACHE_ROOT / 'timed'


def classify_tts_error(exc_or_msg) -> tuple:
    """Map an exception or message into (error_code, clean_reason)."""
    msg = str(exc_or_msg or '').strip()
    low = msg.lower()
    for code in ERROR_CODES:
        if msg.startswith(code + ':') or code.lower() in low:
            return code, msg[:240]
    if 'trống' in low or 'empty' in low and 'audio' not in low:
        return 'EMPTY_TEXT', msg[:240]
    if 'json' in low or 'timestamp' in low or 'không hợp lệ' in low and 'audio' not in low:
        return 'INVALID_TEXT', msg[:240]
    if 'voice' in low and ('not found' in low or 'không tồn tại' in low or 'invalid' in low):
        return 'INVALID_VOICE', msg[:240]
    if 'chưa cài' in low or 'not installed' in low or 'no module named' in low or 'thiếu model' in low:
        return 'MODEL_NOT_FOUND', msg[:240]
    if 'out of memory' in low or 'oom' in low or 'cuda' in low and 'memory' in low:
        return 'GPU_OUT_OF_MEMORY', msg[:240]
    if '429' in low or 'quota' in low or 'rate limit' in low or '401' in low or '403' in low:
        return 'RATE_LIMIT', msg[:240]
    if 'timeout' in low or 'timed out' in low or 'connection' in low or 'network' in low or 'unreachable' in low:
        return 'NETWORK_TIMEOUT', msg[:240]
    if 'ffmpeg' in low or 'atempo' in low:
        return 'FFMPEG_ERROR', msg[:240]
    if 'rỗng' in low or 'không phát hiện tín hiệu' in low or 'empty_audio' in low:
        return 'EMPTY_AUDIO', msg[:240]
    if 'giải mã' in low or 'wav' in low or 'riff' in low:
        return 'INVALID_AUDIO', msg[:240]
    if 'vượt thời lượng' in low or 'overflow' in low:
        return 'DURATION_OVERFLOW', msg[:240]
    return 'WORKER_CRASH', msg[:240]


def log_cue_telemetry(record: dict):
    """Write structured per-cue telemetry to %LOCALAPPDATA%/TunVN/logs/worker.log (§01)."""
    try:
        line = (
            f"TTS_CUE id={record.get('cue_id')} tc={record.get('start_ms')}->{record.get('end_ms')} "
            f"model={record.get('model')} voice={record.get('voice_id')} chars={record.get('chars')} "
            f"target_ms={record.get('target_ms')} actual_ms={record.get('actual_ms')} "
            f"infer_ms={record.get('infer_ms', 0):.1f} ffmpeg_ms={record.get('ffmpeg_ms', 0):.1f} "
            f"retries={record.get('retries', 0)} state={record.get('state')} "
            f"code={record.get('error_code', 'OK')} msg={record.get('error_msg', '')}"
        )
        lvl = 'error' if record.get('state') == 'FAILED' else ('warning' if record.get('state') == 'WARNING' else 'info')
        crash_logger.log_event('worker', line, level=lvl)
    except Exception:
        pass


def validate_wav_integrity(wav_path: Path) -> tuple:
    """Verify WAV file exists, has valid RIFF header, >40ms duration, and non-silent signal.
    Returns (ok, dur_ms, error_code_or_empty)."""
    p = Path(wav_path)
    if not p.is_file():
        return False, 0, 'EMPTY_AUDIO'
    try:
        if p.stat().st_size < 100:
            return False, 0, 'CACHE_CORRUPTED'
        with wave.open(str(p), 'rb') as wf:
            n_frames = wf.getnframes()
            sr = wf.getframerate()
            sw = wf.getsampwidth()
            if sr <= 0 or n_frames <= 0:
                return False, 0, 'EMPTY_AUDIO'
            dur_ms = int(round(n_frames * 1000.0 / sr))
            if dur_ms < 40:
                return False, dur_ms, 'EMPTY_AUDIO'
            raw = wf.readframes(min(n_frames, sr * 10))
            if sw == 2 and len(raw) >= 2:
                samples = array('h')
                samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
                if max((abs(x) for x in samples), default=0) < 60:
                    return False, dur_ms, 'EMPTY_AUDIO'
            return True, dur_ms, ''
    except Exception:
        return False, 0, 'CACHE_CORRUPTED'


def build_raw_cache_key(dubbing_text, provider, model, model_ver, voice_id, lang, speed, pitch, emotion, genre) -> str:
    payload = json.dumps(
        [dubbing_text, provider, model, model_ver, voice_id, lang, round(float(speed), 3), round(float(pitch), 2), emotion, genre],
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:28]


def build_timed_cache_key(raw_key: str, target_ms: int, sync_mode: str) -> str:
    payload = f'{raw_key}|{int(target_ms)}|{sync_mode}'
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:28]


def get_cached_raw(raw_key: str):
    """Return (Path, dur_ms) if raw voice cache is valid; auto-deletes corrupted cache."""
    RAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = RAW_CACHE_DIR / f'{raw_key}.wav'
    if not p.is_file():
        return None, 0
    ok, dur_ms, _err = validate_wav_integrity(p)
    if ok:
        return p, dur_ms
    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass
    return None, 0


def get_cached_timed(timed_key: str):
    """Return (Path, dur_ms) if time-fitted cache is valid; auto-deletes corrupted cache."""
    TIMED_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    p = TIMED_CACHE_DIR / f'{timed_key}.wav'
    if not p.is_file():
        return None, 0
    ok, dur_ms, _err = validate_wav_integrity(p)
    if ok:
        return p, dur_ms
    try:
        p.unlink(missing_ok=True)
    except Exception:
        pass
    return None, 0


def trim_wav_edges_in_memory(src_wav: Path, dst_wav: Path, threshold=90, pad_ms=12) -> tuple:
    """Fast pure-Python edge-silence trim (preserves internal pauses, ZERO FFmpeg spawn when already PCM16 mono!).
    Returns (dur_ms, sample_rate) or (0, 0) if fallback to FFmpeg needed."""
    try:
        with wave.open(str(src_wav), 'rb') as wf:
            if wf.getsampwidth() != 2 or wf.getcomptype() != 'NONE':
                return 0, 0
            nch = wf.getnchannels()
            sr = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        if nch != 1:
            return 0, 0
        samples = array('h')
        samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
        if sys.byteorder != 'little':
            samples.byteswap()
        lo = next((i for i, x in enumerate(samples) if abs(x) >= threshold), None)
        if lo is None:
            raise ValueError('EMPTY_AUDIO: Không phát hiện tín hiệu giọng đọc.')
        hi_rev = next(i for i, x in enumerate(reversed(samples)) if abs(x) >= threshold)
        pad = int(sr * pad_ms / 1000)
        trimmed = samples[max(0, lo - pad):min(len(samples), len(samples) - hi_rev + pad)]
        if len(trimmed) < int(sr * 0.04):
            trimmed = samples
        dst_wav.parent.mkdir(parents=True, exist_ok=True)
        out_arr = trimmed if sys.byteorder == 'little' else array('h', trimmed)
        if sys.byteorder != 'little':
            out_arr.byteswap()
        with wave.open(str(dst_wav), 'wb') as out_wf:
            out_wf.setnchannels(1)
            out_wf.setsampwidth(2)
            out_wf.setframerate(sr)
            out_wf.writeframes(out_arr.tobytes())
        return int(round(len(trimmed) * 1000.0 / sr)), sr
    except ValueError:
        raise
    except Exception:
        return 0, 0


def compute_safe_atempo(actual_ms: int, target_ms: int, lo=0.90, hi=1.15) -> float:
    """Return pitch-preserving time-stretch ratio clamped strictly to [0.90, 1.15] (§09)."""
    if target_ms <= 0 or actual_ms <= 0:
        return 1.0
    ratio = float(actual_ms) / float(target_ms)
    if abs(ratio - 1.0) <= 0.02:
        return 1.0
    if ratio > 1.0:
        return min(hi, ratio)
    return max(lo, ratio)


def detect_audio_overlaps(ordered_results: list) -> list:
    """Detect cues whose synthesized audio end_ms overlaps the next cue's start_ms (§09)."""
    overlaps = []
    for i in range(len(ordered_results) - 1):
        cur = ordered_results[i]
        nxt = ordered_results[i + 1]
        cur_end = int(cur['cue']['a']) + int(cur.get('dur_ms', 0))
        nxt_start = int(nxt['cue']['a'])
        if cur_end > nxt_start + 30:
            overlaps.append((cur['cue']['id'], nxt['cue']['id'], cur_end - nxt_start))
    return overlaps


def release_ollama_vram_if_idle():
    """Politely unload TunVN-managed Ollama Qwen3 models from VRAM (keep_alive=0) before heavy local GPU TTS (§06).
    Never touches any other GPU application."""
    try:
        import ollama_manager as OM
        st = OM.OLLAMA.check_service()
        if not st.get('running'):
            return False
        ps = OM.OLLAMA.api_json('GET', '/api/ps', timeout=2) or {}
        unloaded = False
        for m in ps.get('models') or []:
            nm = m.get('name', '')
            if nm.startswith('qwen3'):
                try:
                    OM.OLLAMA.api_json('POST', '/api/generate', body={'model': nm, 'keep_alive': 0}, timeout=4)
                    unloaded = True
                except Exception:
                    pass
        return unloaded
    except Exception:
        return False
