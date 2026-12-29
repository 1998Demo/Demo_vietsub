"""TunVN • Smart STT High-Precision Engine (100% Offline, Pure NumPy + ONNX + Faster-Whisper).

Provides the complete 12-step precision STT pipeline components with ZERO dependency on
scipy/librosa/torch/sklearn so it runs identically in dev and frozen PyInstaller TunVN.exe:
  1. Precise media probing (audio/video start_time, PTS offset, VFR detection)
  2. Audio quality analysis (SNR, noise floor, speech-band ratio, clipping, cached vocal check)
  3. Silero VAD v5 ONNX speech-region map & 32ms frame probability cache
  4. High-precision Faster-Whisper word-level extraction + windowed long-video chunking & checkpointing
  5. Word-level timestamp acoustic onset/offset refinement & absolute timeline mapping
  6. Offline Speaker Diarization (Pyannote Seg3 ONNX + 3D-Speaker CAM++ ONNX + cosine clustering)
  7. Smart Subtitle Segmentation (pause + punctuation + speaker boundary + CPS/line limits, never cuts words)
  8. Smart Short Dialogue Detection & Interjection Protection (Vietnamese + Chinese + general)
  9. Smart Missing Speech Recovery (Pass 2 padded no-VAD re-scan + optional Pass 3 Large-v3 fallback)
 10. Smart Clean STT (non-destructive, preserves short cues/interjections/real repeats, verifies silence hallucinations)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import wave
from typing import Any, Callable, Optional

import numpy as np

import version_info

MODELS_ROOT = version_info.get_models_root()
DIAR_MODELS_ROOT = MODELS_ROOT / 'diarization'
STT_WHISPER_ROOT = MODELS_ROOT / 'stt_whisper'

# ── DEFAULT HIGH-PRECISION CONFIGURATION (§04) ────────────────────────────────
DEFAULT_WHISPER_PARAMS = {
    'task': 'transcribe',
    'word_timestamps': True,
    'vad_filter': True,
    'beam_size': 5,
    'temperature': 0.0,
    'condition_on_previous_text': False,
    'no_speech_threshold': 0.6,
    'log_prob_threshold': -1.0,
    'compression_ratio_threshold': 2.4,
}

DEFAULT_VAD_PARAMS = {
    'threshold': 0.35,
    'min_speech_duration_ms': 80,
    'min_silence_duration_ms': 180,
    'speech_pad_ms': 200,
}

DEFAULT_SEG_PARAMS = {
    'short_pause_ms': 150,
    'medium_pause_ms': 240,
    'long_pause_ms': 420,
    'max_lines': 2,
    'max_chars_vi': 38,
    'max_chars_cjk': 14,
    'target_cps_vi': 18.0,
    'pref_min_ms': 700,
    'pref_max_ms': 3200,
    'max_dur_cjk_ms': 2800,
    'max_dur_vi_ms': 3800,
}

SPEAKER_MODES = (
    'Tự động',
    '1 nhân vật',
    '2 nhân vật',
    'Nhiều nhân vật',
    'Tắt phân biệt người nói',
)

# ── PROTECTED SHORT INTERJECTIONS (§05) ───────────────────────────────────────
VI_INTERJECTIONS = frozenset({
    'ừ', 'ờ', 'à', 'á', 'ơ', 'ơi', 'hả', 'hử', 'hừ', 'hở', 'gì', 'ai', 'này',
    'đi', 'đợi', 'không', 'ko', 'vâng', 'dạ', 'đúng', 'sai', 'mẹ', 'bố', 'ba',
    'cha', 'anh', 'em', 'chị', 'cô', 'chú', 'bác', 'ông', 'bà', 'con', 'dừng',
    'cứu', 'tránh ra', 'đợi đã', 'khoan', 'thôi', 'nào', 'nhé', 'nha', 'được',
    'rồi', 'chạy', 'nhanh', 'đau', 'ôi', 'trời', 'chết', 'im', 'câm', 'nghe',
    'nhìn', 'xem', 'kìa', 'đây', 'đó', 'sao', 'hả?', 'gì?', 'ai?', 'đừng',
    'xin', 'hãy', 'tốt', 'hay', 'xong', 'lên', 'xuống', 'vào', 'ra', 'về',
    'tới', 'đến', 'biết', 'hiểu', 'rõ', 'phải', 'chứ', 'ừm', 'hm', 'hừm',
})

ZH_INTERJECTIONS = frozenset({
    '啊', '嗯', '哦', '噢', '喂', '好', '走', '是', '不', '谁', '什么', '等等',
    '住手', '不要', '快点', '怎么了', '为什么', '哎', '诶', '咦', '哇', '哼',
    '哈', '嘿', '妈', '爸', '哥', '姐', '弟', '妹', '停', '救命', '让开',
    '别动', '小心', '快', '来', '去', '对', '错', '行', '别', '滚', '闭嘴',
    '听着', '看', '这', '那', '真的', '没有', '好了', '够了', '放手', '放开',
    '太好了', '放炮', '好的', '行了', '对啊', '是的', '没错', '走吧', '快走',
})

EN_INTERJECTIONS = frozenset({
    'yes', 'no', 'yeah', 'yep', 'nah', 'nope', 'hey', 'hi', 'oh', 'ah', 'uh',
    'um', 'huh', 'what', 'who', 'why', 'wait', 'stop', 'go', 'run', 'help',
    'mom', 'dad', 'ok', 'okay', 'sure', 'fine', 'right', 'wrong', 'please',
    'sorry', 'thanks', 'look', 'listen', 'come', 'move', 'watch', 'quiet',
})

ALL_INTERJECTIONS = VI_INTERJECTIONS | ZH_INTERJECTIONS | EN_INTERJECTIONS

HALLUCINATION_RE = re.compile(
    r'(?i)(amara\.org|subtitles?\s+by|transcribed\s+by|captioned\s+by|'
    r'www\.|https?://|订阅|点赞|感谢观看|字幕组|请不吝点赞|谢谢观看|欢迎订阅|'
    r'subscribe\s+to\s+my\s+channel|thank\s+you\s+for\s+watching)'
)
SPECIAL_TOKEN_RE = re.compile(r'<\|[^|]+\|>')
CONTROL_CHAR_RE = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]')
STRONG_PUNCT_END = tuple('.!?。！？…')
SOFT_PUNCT_END = tuple(',;:,，；、')
CJK_RE = re.compile(r'[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]')

_ONNX_SESSIONS: dict[str, Any] = {}
_ONNX_LOCK = threading.Lock()


def is_cjk_text(text: str) -> bool:
    if not text:
        return False
    cjk_n = len(CJK_RE.findall(text))
    return cjk_n >= max(1, len(text.strip()) // 3)


def normalize_token_for_interjection(text: str) -> str:
    s = (text or '').strip().lower()
    s = re.sub(r'[!！?？.。,，;；:：…~～\-—"\'「」『』()（）\[\]【】]+', '', s).strip()
    s = re.sub(r'\s+', ' ', s)
    return s


def is_protected_interjection(text: str) -> bool:
    norm = normalize_token_for_interjection(text)
    if not norm:
        return False
    if norm in ALL_INTERJECTIONS:
        return True
    # Check repeated interjections like "Không! Không! Không!" or "等等 等等"
    parts = norm.split(' ')
    if len(parts) <= 4 and all(p in ALL_INTERJECTIONS for p in parts):
        return True
    return False


# ── WAV READING HELPER (PURE STDLIB + NUMPY) ──────────────────────────────────
def read_wav_mono_f32(wav_path: str | Path) -> tuple[np.ndarray, int]:
    """Read PCM16 WAV into float32 numpy array in [-1.0, 1.0]."""
    with wave.open(str(wav_path), 'rb') as wf:
        sr = wf.getframerate() or 16000
        nch = wf.getnchannels() or 1
        sw = wf.getsampwidth()
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
    if sw == 2:
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        arr = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        arr = np.frombuffer(raw, dtype=np.uint8).astype(np.float32) / 128.0 - 1.0
    if nch > 1:
        arr = arr.reshape(-1, nch).mean(axis=1)
    return arr, sr


def write_wav_slice(src_wav: str | Path, dst_wav: str | Path, start_ms: int, end_ms: int) -> bool:
    """Fast lossless PCM16 slice without spawning FFmpeg."""
    try:
        with wave.open(str(src_wav), 'rb') as wf_in:
            sr = wf_in.getframerate() or 16000
            params = wf_in.getparams()
            nframes = wf_in.getnframes()
            f0 = max(0, int((start_ms / 1000.0) * sr))
            f1 = min(nframes, int((end_ms / 1000.0) * sr))
            if f1 <= f0:
                return False
            wf_in.setpos(f0)
            frames = wf_in.readframes(f1 - f0)
        with wave.open(str(dst_wav), 'wb') as wf_out:
            wf_out.setparams(params)
            wf_out.writeframes(frames)
        return True
    except Exception:
        return False


def segment_rms(audio_f32: np.ndarray, sr: int, start_ms: int, end_ms: int) -> float:
    i0 = max(0, int((start_ms / 1000.0) * sr))
    i1 = min(len(audio_f32), int((end_ms / 1000.0) * sr))
    if i1 <= i0:
        return 0.0
    seg = audio_f32[i0:i1]
    return float(np.sqrt(np.mean(seg * seg) + 1e-12))


# ── STEP 03: AUDIO QUALITY ANALYSIS (§10) ─────────────────────────────────────
def analyze_audio_quality(audio_f32: np.ndarray, sr: int = 16000) -> dict:
    """Analyze audio RMS, noise floor, SNR, speech-band ratio, and BGM heaviness in pure NumPy."""
    if len(audio_f32) < sr // 10:
        return {
            'rms_dbfs': -90.0, 'noise_floor_dbfs': -90.0, 'snr_db': 0.0,
            'speech_band_ratio': 0.5, 'clipping_ratio': 0.0,
            'heavy_bgm_or_noise': False, 'quiet_speech': False,
            'recommended_vad_threshold': 0.35,
        }
    frame_len = max(1, int(sr * 0.05))  # 50ms frames
    n_f = len(audio_f32) // frame_len
    if n_f < 2:
        rms_all = float(np.sqrt(np.mean(audio_f32 * audio_f32) + 1e-12))
        return {
            'rms_dbfs': round(20.0 * math.log10(max(1e-6, rms_all)), 2),
            'noise_floor_dbfs': -60.0, 'snr_db': 20.0,
            'speech_band_ratio': 0.7, 'clipping_ratio': 0.0,
            'heavy_bgm_or_noise': False, 'quiet_speech': rms_all < 0.02,
            'recommended_vad_threshold': 0.30 if rms_all < 0.02 else 0.35,
        }
    frames = audio_f32[:n_f * frame_len].reshape(n_f, frame_len)
    f_rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    noise_floor = float(np.percentile(f_rms, 15))
    speech_lvl = float(np.percentile(f_rms, 85))
    rms_all = float(np.sqrt(np.mean(audio_f32 * audio_f32) + 1e-12))

    rms_dbfs = 20.0 * math.log10(max(1e-6, rms_all))
    noise_dbfs = 20.0 * math.log10(max(1e-6, noise_floor))
    speech_dbfs = 20.0 * math.log10(max(1e-6, speech_lvl))
    snr_db = max(0.0, speech_dbfs - noise_dbfs)
    clipping_ratio = float(np.mean(np.abs(audio_f32) >= 0.985))

    # Speech-band (300..3400Hz) vs full-band spectral energy on up to 60s sample
    step = max(1, len(audio_f32) // (sr * 30))
    sample = audio_f32[::step] if step > 1 else audio_f32
    fft_n = 1024
    n_s = min(400, len(sample) // fft_n)
    speech_ratio = 0.65
    if n_s >= 4:
        win = np.hanning(fft_n).astype(np.float32)
        blks = sample[:n_s * fft_n].reshape(n_s, fft_n) * win
        spec = np.abs(np.fft.rfft(blks, axis=1)) ** 2
        freqs = np.fft.rfftfreq(fft_n, d=1.0 / (sr / step))
        tot_e = float(np.sum(spec) + 1e-12)
        sp_mask = (freqs >= 300.0) & (freqs <= 3400.0)
        speech_ratio = float(np.sum(spec[:, sp_mask]) / tot_e)

    heavy_bgm = (snr_db < 9.5 and noise_dbfs > -36.0) or (speech_ratio < 0.42 and rms_dbfs > -26.0)
    quiet_speech = (speech_dbfs < -28.0)

    # Adaptive VAD threshold (never blindly lower; adjust to actual audio characteristics)
    rec_thresh = 0.35
    if quiet_speech and not heavy_bgm:
        rec_thresh = 0.28
    elif heavy_bgm:
        rec_thresh = 0.40

    return {
        'rms_dbfs': round(rms_dbfs, 2),
        'noise_floor_dbfs': round(noise_dbfs, 2),
        'speech_dbfs': round(speech_dbfs, 2),
        'snr_db': round(snr_db, 2),
        'speech_band_ratio': round(speech_ratio, 3),
        'clipping_ratio': round(clipping_ratio, 5),
        'heavy_bgm_or_noise': bool(heavy_bgm),
        'quiet_speech': bool(quiet_speech),
        'recommended_vad_threshold': rec_thresh,
    }


def find_cached_vocal_stem(source_file: str) -> Optional[Path]:
    """Reuse existing bgm_stem_manager cached vocals.wav if already separated (§10)."""
    try:
        import bgm_stem_manager as BSM
        if hasattr(BSM, 'audio_fingerprint') and hasattr(BSM, 'STEM_CACHE_ROOT'):
            fp = BSM.audio_fingerprint(source_file)
            voc = Path(BSM.STEM_CACHE_ROOT) / fp / 'vocals.wav'
            if voc.is_file() and voc.stat().st_size > 4000:
                return voc
    except Exception:
        pass
    return None


# ── STEP 04: SILERO VAD v5 ONNX (§03, §04) ────────────────────────────────────
def _get_onnx_session(model_path: Path):
    key = str(model_path.resolve())
    with _ONNX_LOCK:
        sess = _ONNX_SESSIONS.get(key)
        if sess is not None:
            return sess
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess = ort.InferenceSession(str(model_path), sess_options=opts, providers=['CPUExecutionProvider'])
        _ONNX_SESSIONS[key] = sess
        return sess


class SileroVADOnnx:
    """Offline Silero VAD v5 ONNX detector (512 samples + 64-sample context at 16kHz).
    Produces both speech regions and a 32ms frame probability array for fast acoustic lookup."""

    MODEL_PATH = DIAR_MODELS_ROOT / 'silero-vad-onnx' / 'silero_vad.onnx'

    @classmethod
    def is_available(cls) -> bool:
        return cls.MODEL_PATH.is_file()

    def __init__(self, model_path: Optional[Path] = None):
        self.model_path = Path(model_path) if model_path else self.MODEL_PATH
        self._sess = None

    def _session(self):
        if self._sess is None and self.model_path.is_file():
            self._sess = _get_onnx_session(self.model_path)
        return self._sess

    def detect_frame_probs(self, audio_f32: np.ndarray, sr: int = 16000,
                           cancel_ev: Optional[threading.Event] = None) -> tuple[np.ndarray, float]:
        """Return (probs_per_frame, frame_ms). frame_ms = 32.0 at 16kHz."""
        if sr != 16000:
            # Linear resample to 16kHz if needed
            n_new = max(1, int(round(len(audio_f32) * 16000.0 / sr)))
            x_old = np.linspace(0.0, 1.0, len(audio_f32), dtype=np.float32)
            x_new = np.linspace(0.0, 1.0, n_new, dtype=np.float32)
            audio_f32 = np.interp(x_new, x_old, audio_f32).astype(np.float32)
            sr = 16000

        chunk = 512  # 32ms at 16kHz
        ctx_len = 64
        frame_ms = (chunk / float(sr)) * 1000.0
        n_chunks = (len(audio_f32) + chunk - 1) // chunk
        if n_chunks == 0:
            return np.zeros((0,), dtype=np.float32), frame_ms

        sess = self._session()
        if sess is None:
            # Energy-based fallback if ONNX file missing
            padded = np.pad(audio_f32, (0, n_chunks * chunk - len(audio_f32)))
            blocks = padded.reshape(n_chunks, chunk)
            rms = np.sqrt(np.mean(blocks * blocks, axis=1) + 1e-12)
            nf = float(np.percentile(rms, 15)) + 1e-5
            probs = np.clip((rms - nf * 1.6) / max(0.02, nf * 6.0), 0.0, 1.0).astype(np.float32)
            return probs, frame_ms

        padded = np.pad(audio_f32, (0, n_chunks * chunk - len(audio_f32)))
        state = np.zeros((2, 1, 128), dtype=np.float32)
        sr_arr = np.array(16000, dtype=np.int64)
        ctx = np.zeros((1, ctx_len), dtype=np.float32)
        probs = np.empty((n_chunks,), dtype=np.float32)

        for i in range(n_chunks):
            if cancel_ev is not None and (i & 63) == 0 and cancel_ev.is_set():
                return probs[:i], frame_ms
            seg = padded[i * chunk:(i + 1) * chunk].reshape(1, chunk)
            inp = np.concatenate([ctx, seg], axis=1)
            out, state = sess.run(None, {'input': inp, 'state': state, 'sr': sr_arr})
            probs[i] = float(out[0, 0])
            ctx = seg[:, -ctx_len:]
        return probs, frame_ms

    def detect_speech_regions(
        self,
        audio_f32: np.ndarray,
        sr: int = 16000,
        threshold: float = 0.35,
        min_speech_duration_ms: int = 80,
        min_silence_duration_ms: int = 180,
        speech_pad_ms: int = 150,
        cancel_ev: Optional[threading.Event] = None,
    ) -> tuple[list[dict], np.ndarray, float]:
        """Run Silero VAD and return (speech_regions, frame_probs, frame_ms)."""
        probs, frame_ms = self.detect_frame_probs(audio_f32, sr=sr, cancel_ev=cancel_ev)
        total_ms = int(round((len(audio_f32) / float(max(1, sr))) * 1000.0))
        if len(probs) == 0:
            return [], probs, frame_ms

        neg_thresh = max(0.10, threshold - 0.15)
        min_speech_frames = max(1, int(round(min_speech_duration_ms / frame_ms)))
        min_sil_frames = max(1, int(round(min_silence_duration_ms / frame_ms)))
        pad_ms = max(0, int(speech_pad_ms))

        regions = []
        triggered = False
        start_f = 0
        sil_count = 0

        for idx, pr in enumerate(probs):
            if pr >= threshold:
                if not triggered:
                    triggered = True
                    start_f = idx
                sil_count = 0
            elif triggered and pr < neg_thresh:
                sil_count += 1
                if sil_count >= min_sil_frames:
                    end_f = idx - sil_count + 1
                    if end_f - start_f >= min_speech_frames:
                        a_ms = max(0, int(round(start_f * frame_ms)) - pad_ms)
                        b_ms = min(total_ms, int(round(end_f * frame_ms)) + pad_ms)
                        sl = probs[start_f:max(start_f + 1, end_f)]
                        regions.append({
                            'start_ms': a_ms,
                            'end_ms': b_ms,
                            'max_prob': round(float(np.max(sl)), 3),
                            'mean_prob': round(float(np.mean(sl)), 3),
                            'rms': round(segment_rms(audio_f32, sr, a_ms, b_ms), 5),
                        })
                    triggered = False
                    sil_count = 0

        if triggered:
            end_f = len(probs)
            if end_f - start_f >= min_speech_frames:
                a_ms = max(0, int(round(start_f * frame_ms)) - pad_ms)
                b_ms = total_ms
                sl = probs[start_f:end_f]
                regions.append({
                    'start_ms': a_ms,
                    'end_ms': b_ms,
                    'max_prob': round(float(np.max(sl)), 3),
                    'mean_prob': round(float(np.mean(sl)), 3),
                    'rms': round(segment_rms(audio_f32, sr, a_ms, b_ms), 5),
                })

        # Merge slightly overlapping padded regions cleanly without bridging real silences
        merged = []
        for reg in regions:
            if merged and reg['start_ms'] <= merged[-1]['end_ms']:
                prev = merged[-1]
                prev['end_ms'] = max(prev['end_ms'], reg['end_ms'])
                prev['max_prob'] = max(prev['max_prob'], reg['max_prob'])
                prev['mean_prob'] = round(0.5 * (prev['mean_prob'] + reg['mean_prob']), 3)
                prev['rms'] = max(prev['rms'], reg['rms'])
            else:
                merged.append(reg)
        return merged, probs, frame_ms


def query_vad_prob(frame_probs: Optional[np.ndarray], frame_ms: float, start_ms: int, end_ms: int) -> tuple[float, float]:
    """O(1) lookup of (max_prob, mean_prob) in [start_ms, end_ms] from Silero VAD frame array."""
    if frame_probs is None or len(frame_probs) == 0 or frame_ms <= 0:
        return 1.0, 1.0
    i0 = max(0, int(start_ms // frame_ms))
    i1 = min(len(frame_probs), max(i0 + 1, int(math.ceil(end_ms / frame_ms))))
    if i0 >= len(frame_probs):
        return 0.0, 0.0
    sl = frame_probs[i0:i1]
    return float(np.max(sl)), float(np.mean(sl))


# ── STEP 07: OFFLINE SPEAKER DIARIZATION (PYANNOTE SEG3 + CAM++ ONNX) ────────
def _hz_to_mel(hz: np.ndarray) -> np.ndarray:
    return 1127.0 * np.log(1.0 + hz / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (np.exp(mel / 1127.0) - 1.0)


_MEL_FB_CACHE: dict[tuple[int, int, int], np.ndarray] = {}


def _get_mel_filterbank(sr: int = 16000, n_fft: int = 512, n_mels: int = 80) -> np.ndarray:
    key = (sr, n_fft, n_mels)
    fb = _MEL_FB_CACHE.get(key)
    if fb is not None:
        return fb
    low_mel = _hz_to_mel(np.array(20.0))
    high_mel = _hz_to_mel(np.array(sr / 2.0 - 400.0))
    mel_pts = np.linspace(low_mel, high_mel, n_mels + 2)
    hz_pts = _mel_to_hz(mel_pts)
    bins = np.floor((n_fft + 1) * hz_pts / sr).astype(np.int32)
    fb = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float32)
    for m in range(1, n_mels + 1):
        f_left, f_center, f_right = bins[m - 1], bins[m], bins[m + 1]
        if f_center > f_left:
            fb[m - 1, f_left:f_center] = (np.arange(f_left, f_center) - f_left) / float(f_center - f_left)
        if f_right > f_center:
            fb[m - 1, f_center:f_right] = (f_right - np.arange(f_center, f_right)) / float(f_right - f_center)
    _MEL_FB_CACHE[key] = fb
    return fb


def compute_kaldi_fbank80(audio_f32: np.ndarray, sr: int = 16000) -> np.ndarray:
    """Pure-NumPy Kaldi-compatible 80-dim log-Mel Fbank (25ms frame, 10ms hop, pre-emphasis, CMVN)
    for 3D-Speaker CAM++ ONNX."""
    if len(audio_f32) < 400:
        audio_f32 = np.pad(audio_f32, (0, 400 - len(audio_f32)))
    # Pre-emphasis
    x = np.empty_like(audio_f32)
    x[0] = audio_f32[0]
    x[1:] = audio_f32[1:] - 0.97 * audio_f32[:-1]
    win_len = int(sr * 0.025)  # 400
    hop_len = int(sr * 0.010)  # 160
    n_fft = 512
    n_frames = 1 + max(0, (len(x) - win_len) // hop_len)
    strides = (x.strides[0] * hop_len, x.strides[0])
    frames = np.lib.stride_tricks.as_strided(x, shape=(n_frames, win_len), strides=strides).copy()
    # DC removal + Povey/Hamming window
    frames -= frames.mean(axis=1, keepdims=True)
    frames *= np.hamming(win_len).astype(np.float32)
    spec = np.abs(np.fft.rfft(frames, n=n_fft, axis=1)) ** 2
    fb = _get_mel_filterbank(sr, n_fft, 80)
    mel_e = np.maximum(1e-10, spec @ fb.T)
    fbank = np.log(mel_e).astype(np.float32)
    # Utterance-level mean normalization (required by 3D-Speaker CAM++)
    fbank -= fbank.mean(axis=0, keepdims=True)
    return fbank


def _agglomerative_cosine_cluster(
    embeddings: np.ndarray,
    target_k: Optional[int] = None,
    max_k: int = 8,
    distance_threshold: float = 0.48,
) -> list[int]:
    """Pure-NumPy average-linkage agglomerative clustering on L2-normalized speaker embeddings."""
    n = len(embeddings)
    if n == 0:
        return []
    if n == 1:
        return [0]
    if target_k == 1:
        return [0] * n

    # Normalize
    norms = np.linalg.norm(embeddings, axis=1, keepdims=True)
    emb = embeddings / np.maximum(norms, 1e-8)
    sim_mat = np.clip(emb @ emb.T, -1.0, 1.0)
    dist_mat = 1.0 - sim_mat

    clusters: list[list[int]] = [[i] for i in range(n)]
    while len(clusters) > 1:
        if target_k is not None and len(clusters) <= target_k:
            break
        best_d = 2.0
        best_pair = (0, 1)
        m = len(clusters)
        for i in range(m):
            ci = clusters[i]
            for j in range(i + 1, m):
                cj = clusters[j]
                d = float(np.mean(dist_mat[np.ix_(ci, cj)]))
                if d < best_d:
                    best_d = d
                    best_pair = (i, j)
        if target_k is None and best_d > distance_threshold and len(clusters) <= max_k:
            break
        i, j = best_pair
        clusters[i] = clusters[i] + clusters[j]
        clusters.pop(j)

    # Order cluster IDs by first appearance in timeline so SPEAKER_01 is the first speaker
    clusters.sort(key=lambda c: min(c))
    labels = [0] * n
    for cid, members in enumerate(clusters):
        for idx in members:
            labels[idx] = cid
    return labels


class OfflineSpeakerDiarizer:
    """Offline Speaker Diarization using installed ONNX models:
    - Pyannote Segmentation 3.0 ONNX (speaker turn & overlap detection)
    - 3D-Speaker CAM++ ONNX (192-dim voiceprint embeddings)
    Requires ZERO tokens or internet access. Gracefully degrades if models are absent."""

    CAMPP_PATH = DIAR_MODELS_ROOT / 'campp-speaker-onnx' / '3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx'
    PYANNOTE_INT8_PATH = DIAR_MODELS_ROOT / 'pyannote-seg3-onnx' / 'model.int8.onnx'
    PYANNOTE_FP32_PATH = DIAR_MODELS_ROOT / 'pyannote-seg3-onnx' / 'model.onnx'

    @classmethod
    def status(cls) -> dict:
        has_campp = cls.CAMPP_PATH.is_file()
        has_pyannote = cls.PYANNOTE_INT8_PATH.is_file() or cls.PYANNOTE_FP32_PATH.is_file()
        return {
            'available': bool(has_campp),
            'has_campp': has_campp,
            'has_pyannote': has_pyannote,
            'backend': ('Pyannote-Seg3 + CAM++ ONNX' if (has_campp and has_pyannote) else ('CAM++ ONNX' if has_campp else 'Chưa cài model diarization')),
        }

    def __init__(self):
        self._campp = None
        self._pyannote = None

    def _get_campp(self):
        if self._campp is None and self.CAMPP_PATH.is_file():
            self._campp = _get_onnx_session(self.CAMPP_PATH)
        return self._campp

    def _get_pyannote(self):
        if self._pyannote is None:
            p = self.PYANNOTE_INT8_PATH if self.PYANNOTE_INT8_PATH.is_file() else self.PYANNOTE_FP32_PATH
            if p.is_file():
                self._pyannote = _get_onnx_session(p)
        return self._pyannote

    def detect_overlaps_and_turns(
        self,
        audio_f32: np.ndarray,
        sr: int = 16000,
        cancel_ev: Optional[threading.Event] = None,
    ) -> tuple[list[tuple[int, int]], list[int]]:
        """Run Pyannote Segmentation 3.0 ONNX in 10s windows to find:
        - overlap_regions: list[(start_ms, end_ms)] where >=2 speakers talk simultaneously
        - turn_points_ms: list[int] where active speaker changes."""
        sess = self._get_pyannote()
        if sess is None or len(audio_f32) < sr // 2:
            return [], []
        win_s = 10.0
        hop_s = 5.0
        win_n = int(win_s * sr)
        hop_n = int(hop_s * sr)
        total_n = len(audio_f32)
        in_name = sess.get_inputs()[0].name

        overlaps: list[tuple[int, int]] = []
        turns: list[int] = []

        pos = 0
        while pos < total_n:
            if cancel_ev is not None and cancel_ev.is_set():
                break
            chunk = audio_f32[pos:pos + win_n]
            actual_len = len(chunk)
            if actual_len < sr // 4:
                break
            if actual_len < win_n:
                chunk = np.pad(chunk, (0, win_n - actual_len))
            inp = chunk.reshape(1, 1, win_n).astype(np.float32)
            logits = sess.run(None, {in_name: inp})[0][0]  # (T_frames, 7)
            cls_ids = np.argmax(logits, axis=-1)
            n_tf = len(cls_ids)
            frame_ms = (win_s * 1000.0) / max(1, n_tf)
            base_ms = int(round((pos / float(sr)) * 1000.0))
            valid_tf = int(round((actual_len / float(sr)) * 1000.0 / max(1.0, frame_ms)))

            prev_cls = 0
            ov_start = None
            for fi in range(min(n_tf, valid_tf)):
                c = int(cls_ids[fi])
                t_ms = base_ms + int(round(fi * frame_ms))
                if c in (4, 5, 6):
                    if ov_start is None:
                        ov_start = t_ms
                else:
                    if ov_start is not None:
                        if t_ms - ov_start >= 150:
                            overlaps.append((ov_start, t_ms))
                        ov_start = None
                if prev_cls in (1, 2, 3) and c in (1, 2, 3) and c != prev_cls:
                    turns.append(t_ms)
                if c != 0:
                    prev_cls = c
            if ov_start is not None:
                end_t = base_ms + int(round(min(n_tf, valid_tf) * frame_ms))
                if end_t - ov_start >= 150:
                    overlaps.append((ov_start, end_t))
            if pos + win_n >= total_n:
                break
            pos += hop_n

        # Deduplicate overlapping windows
        overlaps.sort()
        merged_ov: list[tuple[int, int]] = []
        for a, b in overlaps:
            if merged_ov and a <= merged_ov[-1][1] + 100:
                merged_ov[-1] = (merged_ov[-1][0], max(merged_ov[-1][1], b))
            else:
                merged_ov.append((a, b))
        turns.sort()
        dedup_turns: list[int] = []
        for t in turns:
            if not dedup_turns or t - dedup_turns[-1] >= 250:
                dedup_turns.append(t)
        return merged_ov, dedup_turns

    def extract_embedding(self, audio_f32: np.ndarray, sr: int, start_ms: int, end_ms: int) -> Optional[np.ndarray]:
        """Extract 192-dim L2-normalized CAM++ speaker embedding for [start_ms, end_ms]."""
        sess = self._get_campp()
        if sess is None:
            return None
        i0 = max(0, int((start_ms / 1000.0) * sr))
        i1 = min(len(audio_f32), int((end_ms / 1000.0) * sr))
        seg = audio_f32[i0:i1]
        if len(seg) < int(sr * 0.25):
            return None
        # Limit to 6s centered for fast, clean embedding
        max_len = int(sr * 6.0)
        if len(seg) > max_len:
            mid = len(seg) // 2
            seg = seg[mid - max_len // 2:mid + max_len // 2]
        fbank = compute_kaldi_fbank80(seg, sr=sr)
        inp = fbank[np.newaxis, :, :]
        in_name = sess.get_inputs()[0].name
        emb = sess.run(None, {in_name: inp})[0][0].astype(np.float32)
        nrm = float(np.linalg.norm(emb))
        if nrm < 1e-8:
            return None
        return emb / nrm

    def diarize_cues(
        self,
        cues: list[dict],
        audio_f32: np.ndarray,
        sr: int = 16000,
        speaker_mode: str = 'Tự động',
        cancel_ev: Optional[threading.Event] = None,
    ) -> dict:
        """Assign consistent SPEAKER_01..SPEAKER_N to cues (and their words), detect overlaps,
        and handle ultra-short segments safely without blind alternation (§07)."""
        if not cues or speaker_mode == 'Tắt phân biệt người nói':
            return {'enabled': False, 'speaker_count': 0, 'overlap_count': 0, 'turn_points_ms': []}

        if speaker_mode == '1 nhân vật':
            for c in cues:
                c['speaker_id'] = 'SPEAKER_01'
                c['speaker_conf'] = 1.0
                for w in c.get('words') or []:
                    w['speaker_id'] = 'SPEAKER_01'
            return {'enabled': True, 'speaker_count': 1, 'overlap_count': 0, 'turn_points_ms': []}

        if not self.status()['available']:
            return {'enabled': False, 'speaker_count': 0, 'overlap_count': 0, 'turn_points_ms': [], 'reason': 'Model diarization chưa cài'}

        overlaps, turn_points = self.detect_overlaps_and_turns(audio_f32, sr=sr, cancel_ev=cancel_ev)

        # Extract embeddings for cues with sufficient duration (>= 400ms)
        valid_indices = []
        valid_embs = []
        short_indices = []

        for idx, c in enumerate(cues):
            if cancel_ev is not None and cancel_ev.is_set():
                break
            dur = int(c['end_ms']) - int(c['start_ms'])
            # Mark overlap if cue intersects a Pyannote overlap region by >= 180ms
            is_ov = any(min(c['end_ms'], ob) - max(c['start_ms'], oa) >= 180 for oa, ob in overlaps)
            c['overlap'] = is_ov
            if dur >= 420:
                emb = self.extract_embedding(audio_f32, sr, c['start_ms'], c['end_ms'])
                if emb is not None:
                    valid_indices.append(idx)
                    valid_embs.append(emb)
                else:
                    short_indices.append(idx)
            else:
                short_indices.append(idx)

        if not valid_embs:
            # All cues were ultra-short — cannot reliably cluster voices
            for c in cues:
                c['speaker_id'] = 'SPEAKER_01' if len(cues) == 1 else 'SPEAKER_UNKNOWN'
                c['speaker_conf'] = 0.35
                for w in c.get('words') or []:
                    w['speaker_id'] = c['speaker_id']
            return {'enabled': True, 'speaker_count': 1 if len(cues) == 1 else 0, 'overlap_count': sum(1 for c in cues if c.get('overlap')), 'turn_points_ms': turn_points}

        target_k = None
        max_k = 8
        dist_thresh = 0.46
        if speaker_mode == '2 nhân vật':
            target_k = min(2, len(valid_embs))
        elif speaker_mode == 'Nhiều nhân vật':
            dist_thresh = 0.42
            max_k = 10

        emb_arr = np.stack(valid_embs, axis=0)
        labels = _agglomerative_cosine_cluster(emb_arr, target_k=target_k, max_k=max_k, distance_threshold=dist_thresh)

        # Compute speaker centroids for short-segment matching & confidence scoring
        centroids: dict[int, np.ndarray] = {}
        for lab in set(labels):
            pts = emb_arr[[i for i, l in enumerate(labels) if l == lab]]
            cent = pts.mean(axis=0)
            cent /= max(1e-8, float(np.linalg.norm(cent)))
            centroids[lab] = cent

        for pos_i, cue_idx in enumerate(valid_indices):
            lab = labels[pos_i]
            spk_id = f'SPEAKER_{lab + 1:02d}'
            sim = float(np.dot(emb_arr[pos_i], centroids[lab]))
            cues[cue_idx]['speaker_id'] = spk_id
            cues[cue_idx]['speaker_conf'] = round(max(0.0, min(1.0, (sim + 1.0) * 0.5)), 3)
            for w in cues[cue_idx].get('words') or []:
                w['speaker_id'] = spk_id

        # Assign ultra-short segments: try embedding match if >= 250ms, else neighbor/turn reference
        for cue_idx in short_indices:
            c = cues[cue_idx]
            dur = int(c['end_ms']) - int(c['start_ms'])
            emb = self.extract_embedding(audio_f32, sr, c['start_ms'], c['end_ms']) if dur >= 250 else None
            if emb is not None and centroids:
                best_lab, best_sim = max(((l, float(np.dot(emb, cent))) for l, cent in centroids.items()), key=lambda x: x[1])
                if best_sim >= 0.45:
                    spk_id = f'SPEAKER_{best_lab + 1:02d}'
                    c['speaker_id'] = spk_id
                    c['speaker_conf'] = round(max(0.0, min(1.0, (best_sim + 1.0) * 0.5)), 3)
                    for w in c.get('words') or []:
                        w['speaker_id'] = spk_id
                    continue
            # Check nearby cue within 900ms if no Pyannote turn boundary separates them
            prev_c = cues[cue_idx - 1] if cue_idx > 0 else None
            next_c = cues[cue_idx + 1] if cue_idx + 1 < len(cues) else None
            assigned = 'SPEAKER_UNKNOWN'
            conf = 0.35
            if prev_c and prev_c.get('speaker_id', '').startswith('SPEAKER_0'):
                gap = c['start_ms'] - prev_c['end_ms']
                has_turn = any(prev_c['end_ms'] - 100 <= tp <= c['start_ms'] + 100 for tp in turn_points)
                if 0 <= gap <= 800 and not has_turn:
                    assigned = prev_c['speaker_id']
                    conf = 0.55
            if assigned == 'SPEAKER_UNKNOWN' and next_c and next_c.get('speaker_id', '').startswith('SPEAKER_0'):
                gap = next_c['start_ms'] - c['end_ms']
                has_turn = any(c['end_ms'] - 100 <= tp <= next_c['start_ms'] + 100 for tp in turn_points)
                if 0 <= gap <= 800 and not has_turn:
                    assigned = next_c['speaker_id']
                    conf = 0.50
            c['speaker_id'] = assigned
            c['speaker_conf'] = conf
            for w in c.get('words') or []:
                w['speaker_id'] = assigned

        n_spk = len({c.get('speaker_id') for c in cues if str(c.get('speaker_id', '')).startswith('SPEAKER_0')})
        ov_cnt = sum(1 for c in cues if c.get('overlap'))
        return {
            'enabled': True,
            'speaker_count': n_spk,
            'overlap_count': ov_cnt,
            'turn_points_ms': turn_points,
        }


# ── STEP 06: WORD-LEVEL TIMESTAMP ALIGNMENT & REFINEMENT (§06) ───────────────
def refine_word_and_cue_timestamps(
    cues: list[dict],
    audio_f32: Optional[np.ndarray],
    sr: int,
    total_dur_ms: int,
    frame_probs: Optional[np.ndarray] = None,
    frame_ms: float = 32.0,
) -> list[dict]:
    """Tighten cue/word start & end timestamps to actual spoken audio boundaries,
    enforce monotonic order, prevent negative or out-of-range timestamps, and never overlap next cue."""
    if not cues:
        return []
    out = []
    word_counter = 0
    for item in cues:
        words = item.get('words') or []
        if words:
            clean_words = []
            for w in words:
                wt = str(w.get('text') or w.get('word') or '')
                if not wt.strip():
                    continue
                wa = max(0, min(total_dur_ms, int(round(w.get('start_ms', 0)))))
                wb = max(wa + 20, min(total_dur_ms, int(round(w.get('end_ms', wa + 60)))))
                word_counter += 1
                clean_words.append({
                    'id': w.get('id') or f'w_{word_counter:05d}',
                    'text': wt,
                    'start_ms': wa,
                    'end_ms': wb,
                    'confidence': w.get('confidence'),
                    'speaker_id': w.get('speaker_id') or item.get('speaker_id', ''),
                })
            if clean_words:
                a_ms = clean_words[0]['start_ms']
                b_ms = clean_words[-1]['end_ms']
                words = clean_words
            else:
                a_ms = max(0, min(total_dur_ms, int(item['start_ms'])))
                b_ms = max(a_ms + 80, min(total_dur_ms, int(item['end_ms'])))
        else:
            a_ms = max(0, min(total_dur_ms, int(item['start_ms'])))
            b_ms = max(a_ms + 80, min(total_dur_ms, int(item['end_ms'])))

        # Acoustic onset/offset trim for leading/trailing silence > 80ms inside a cue
        if audio_f32 is not None and len(audio_f32) > 0 and (b_ms - a_ms) > 220:
            i0 = max(0, int((a_ms / 1000.0) * sr))
            i1 = min(len(audio_f32), int((b_ms / 1000.0) * sr))
            seg = audio_f32[i0:i1]
            win = max(1, int(sr * 0.02))  # 20ms
            nw = len(seg) // win
            if nw >= 6:
                blks = seg[:nw * win].reshape(nw, win)
                rms = np.sqrt(np.mean(blks * blks, axis=1) + 1e-12)
                peak = float(np.max(rms))
                thr = max(0.004, peak * 0.08)
                active = np.where(rms >= thr)[0]
                if len(active) > 0:
                    lead_trim = int(active[0]) * 20
                    trail_trim = int(nw - 1 - active[-1]) * 20
                    if 80 <= lead_trim <= 450:
                        a_ms = min(b_ms - 80, a_ms + lead_trim - 30)
                    if 80 <= trail_trim <= 450:
                        b_ms = max(a_ms + 80, b_ms - trail_trim + 40)

        a_ms = max(0, min(total_dur_ms, int(a_ms)))
        b_ms = max(a_ms + 60, min(total_dur_ms, int(b_ms)))
        if b_ms <= a_ms:
            continue

        row = dict(item)
        row['start_ms'] = a_ms
        row['end_ms'] = b_ms
        row['words'] = words
        out.append(row)

    out.sort(key=lambda x: (x['start_ms'], x['end_ms']))
    # Prevent cue end from bleeding into next cue start
    for i in range(len(out) - 1):
        if out[i]['end_ms'] > out[i + 1]['start_ms']:
            mid = max(out[i]['start_ms'] + 60, out[i + 1]['start_ms'] - 15)
            out[i]['end_ms'] = min(out[i]['end_ms'], mid)
            if out[i]['end_ms'] <= out[i]['start_ms']:
                out[i]['end_ms'] = out[i]['start_ms'] + 60
    return out


# ── STEP 08: SMART SUBTITLE SEGMENTATION (§08) ────────────────────────────────
def _join_words_text(words: list[dict]) -> str:
    """Join Whisper word tokens cleanly without double spaces or broken CJK spacing."""
    if not words:
        return ''
    raw = ''.join(str(w.get('text') or w.get('word') or '') for w in words)
    return re.sub(r'\s+', ' ', raw).strip()


def segment_words_smart(
    raw_segments: list[dict],
    turn_points_ms: Optional[list[int]] = None,
    seg_cfg: Optional[dict] = None,
) -> list[dict]:
    """Smart Subtitle Segmentation combining pauses, punctuation, speaker turns,
    duration, and display limits WITHOUT ever deleting words or merging two speakers (§08)."""
    cfg = dict(DEFAULT_SEG_PARAMS)
    if seg_cfg:
        cfg.update(seg_cfg)
    short_p = int(cfg['short_pause_ms'])
    med_p = int(cfg['medium_pause_ms'])
    long_p = int(cfg['long_pause_ms'])
    max_lines = max(1, int(cfg['max_lines']))
    max_chars_vi = int(cfg['max_chars_vi'])
    max_chars_cjk = int(cfg['max_chars_cjk'])
    pref_max_ms = int(cfg['pref_max_ms'])
    max_dur_cjk_ms = int(cfg.get('max_dur_cjk_ms', 2800))
    max_dur_vi_ms = int(cfg.get('max_dur_vi_ms', 3800))
    turns = sorted(turn_points_ms or [])

    def _has_turn_between(t1: int, t2: int) -> bool:
        for tp in turns:
            if t1 - 60 <= tp <= t2 + 60:
                return True
            if tp > t2 + 60:
                break
        return False

    def _split_unworded_segment(seg_dict: dict) -> list[dict]:
        """Fallback splitter for long segments without word timestamps (e.g. FunASR/Gemini/no-word fallback)."""
        txt = (seg_dict.get('text') or '').strip()
        a_ms, b_ms = int(seg_dict['start_ms']), int(seg_dict['end_ms'])
        dur = max(1, b_ms - a_ms)
        cjk = is_cjk_text(txt)
        lim = max_chars_cjk if cjk else (max_chars_vi * max_lines)
        max_d = max_dur_cjk_ms if cjk else max_dur_vi_ms
        if len(txt) <= lim and dur <= max_d:
            return [dict(seg_dict)]
        parts = [p.strip() for p in re.split(r'(?<=[。！？!?，,;；…])\s*', txt) if p.strip()]
        if len(parts) <= 1:
            return [dict(seg_dict)]
        tot_len = max(1, sum(len(p) for p in parts))
        cur_a = a_ms
        subs = []
        for idx, pt in enumerate(parts):
            share = max(120, int(round(dur * (len(pt) / float(tot_len)))))
            cur_b = b_ms if idx == len(parts) - 1 else min(b_ms, cur_a + share)
            if cur_b <= cur_a:
                cur_b = min(b_ms, cur_a + 120)
            row = dict(seg_dict)
            row['start_ms'] = cur_a
            row['end_ms'] = cur_b
            row['text'] = pt
            row['words'] = []
            subs.append(row)
            cur_a = cur_b
        return subs

    result: list[dict] = []
    for seg in raw_segments:
        words = seg.get('words') or []
        if not words:
            txt = (seg.get('text') or '').strip()
            if txt:
                result.extend(_split_unworded_segment(seg))
            continue

        group: list[dict] = []

        def _flush(grp: list[dict]):
            if not grp:
                return
            txt = _join_words_text(grp)
            if not txt:
                return
            confs = [w['confidence'] for w in grp if w.get('confidence') is not None]
            avg_c = round(sum(confs) / len(confs), 3) if confs else seg.get('confidence')
            spk = grp[0].get('speaker_id') or seg.get('speaker_id', '')
            result.append({
                'start_ms': int(grp[0]['start_ms']),
                'end_ms': int(grp[-1]['end_ms']),
                'text': txt,
                'confidence': avg_c,
                'speaker_id': spk,
                'words': list(grp),
                'recovered': bool(seg.get('recovered', False)),
            })

        for w in words:
            if not group:
                group.append(w)
                continue
            prev = group[-1]
            gap_ms = int(w['start_ms']) - int(prev['end_ms'])
            cur_text = _join_words_text(group)
            cur_dur = int(prev['end_ms']) - int(group[0]['start_ms'])
            prev_txt = str(prev.get('text') or '').rstrip()
            cjk = is_cjk_text(cur_text)
            # CJK expands 3-4x when translated to Vietnamese: keep each CJK cue to 1 crisp sentence (<= 14 chars, <= 2.8s)!
            max_chars = max_chars_cjk if cjk else min(74, max_chars_vi * max_lines)
            hard_max_dur = max_dur_cjk_ms if cjk else max_dur_vi_ms

            prev_spk = prev.get('speaker_id') or ''
            cur_spk = w.get('speaker_id') or ''

            should_split = False
            # 1. Mandatory split on speaker change or Pyannote turn boundary
            if prev_spk and cur_spk and prev_spk != cur_spk:
                should_split = True
            elif gap_ms >= 90 and _has_turn_between(int(prev['end_ms']), int(w['start_ms'])):
                should_split = True
            # 2. Long pause (>= 420ms) -> separate utterance/rhythm
            elif gap_ms >= long_p:
                should_split = True
            # 3. Strong sentence punctuation -> ALWAYS split for CJK (1 sentence = 1 subtitle matching mouth!)
            elif prev_txt.endswith(STRONG_PUNCT_END):
                if cjk or gap_ms >= short_p or is_protected_interjection(cur_text) or len(cur_text) >= 18:
                    should_split = True
            # 4. Soft punctuation (comma/semicolon) -> split once clause is meaningful so we never merge 2-3 clauses
            elif prev_txt.endswith(SOFT_PUNCT_END):
                if (cjk and (len(cur_text) >= 4 or cur_dur >= 850)) or ((not cjk) and (len(cur_text) >= 20 or cur_dur >= 1400 or gap_ms >= short_p)):
                    should_split = True
            # 5. Medium pause (180-240ms+) with reasonable length
            elif gap_ms >= (180 if cjk else med_p) and (len(cur_text) >= (4 if cjk else 16) or cur_dur >= 950):
                should_split = True
            # 6. Hard lip-sync length / duration cap (never create 6-second mega-cues!)
            elif len(cur_text) >= max_chars or cur_dur >= hard_max_dur:
                should_split = True
            elif cur_dur >= (2000 if cjk else pref_max_ms) and gap_ms >= 60:
                should_split = True

            if should_split:
                _flush(group)
                group = [w]
            else:
                group.append(w)
        _flush(group)
    return result


# ── STEP 09: SUBTITLE QUALITY VALIDATOR & ABNORMAL CUE DETECTION (§09) ───────
STT_ANOMALY_CATALOG = {
    'STT_ABNORMAL_DURATION': 'Thời lượng phụ đề kéo dài bất thường',
    'STT_LOW_TEXT_DENSITY': 'Mật độ chữ quá thấp so với thời lượng (nghi 1-2 ký tự kéo dài)',
    'STT_POSSIBLE_MISSING_SPEECH': 'Nghi bỏ sót lời thoại trong khoảng thời gian phụ đề',
    'STT_INTERNAL_SILENCE': 'Có khoảng im lặng dài nằm giữa clip phụ đề',
    'STT_INVALID_TIMESTAMP': 'Timestamp không hợp lệ (âm hoặc đảo ngược)',
    'STT_OVERLAP_TIMESTAMP': 'Timestamp chồng lấn bất thường với câu kế tiếp',
}


class SubtitleQualityValidator:
    """Detects abnormal STT cues (e.g., 1 char stretching 25 seconds, internal silence >1.2s,
    low text density, invalid/overlapping timestamps) WITHOUT deleting short valid utterances (§09)."""

    @staticmethod
    def _clean_len(text: str) -> int:
        return len(re.sub(r'[\s\W_]+', '', str(text or '')))

    @classmethod
    def check_cue(
        cls,
        cue: dict,
        index: int = 0,
        frame_probs: Optional[np.ndarray] = None,
        frame_ms: float = 32.0,
        next_cue: Optional[dict] = None,
    ) -> Optional[dict]:
        a_ms = int(cue.get('start_ms', cue.get('a', 0)))
        b_ms = int(cue.get('end_ms', cue.get('b', a_ms)))
        dur_ms = b_ms - a_ms
        dur_s = dur_ms / 1000.0
        txt = str(cue.get('text') or '').strip()
        n_ch = cls._clean_len(txt)
        codes: list[str] = []

        if a_ms < 0 or dur_ms <= 0:
            codes.append('STT_INVALID_TIMESTAMP')
        if next_cue is not None:
            na = int(next_cue.get('start_ms', next_cue.get('a', b_ms)))
            if b_ms > na + 120:
                codes.append('STT_OVERLAP_TIMESTAMP')

        # §09 exact abnormal duration & low text density rules
        if n_ch == 1 and dur_s > 2.5:
            codes.extend(['STT_ABNORMAL_DURATION', 'STT_LOW_TEXT_DENSITY', 'STT_POSSIBLE_MISSING_SPEECH'])
        elif n_ch == 2 and dur_s > 3.0:
            codes.extend(['STT_ABNORMAL_DURATION', 'STT_LOW_TEXT_DENSITY', 'STT_POSSIBLE_MISSING_SPEECH'])
        elif 0 < n_ch < 5 and dur_s > 5.0:
            codes.extend(['STT_ABNORMAL_DURATION', 'STT_LOW_TEXT_DENSITY', 'STT_POSSIBLE_MISSING_SPEECH'])
        elif dur_s > 15.0:
            codes.extend(['STT_ABNORMAL_DURATION', 'STT_POSSIBLE_MISSING_SPEECH'])
        elif dur_s > 8.0:
            codes.append('STT_ABNORMAL_DURATION')

        if dur_s >= 3.0 and n_ch > 0:
            cjk = is_cjk_text(txt)
            density = n_ch / max(0.1, dur_s)
            if (cjk and density < 0.55) or ((not cjk) and density < 1.2):
                codes.append('STT_LOW_TEXT_DENSITY')
                if dur_s >= 5.0:
                    codes.append('STT_POSSIBLE_MISSING_SPEECH')

        # Check for internal Silero VAD silence gap >= 1200ms inside a long cue (>= 3.0s)
        if frame_probs is not None and len(frame_probs) > 0 and dur_s >= 3.0 and frame_ms > 0:
            i0 = max(0, int(a_ms // frame_ms))
            i1 = min(len(frame_probs), int(math.ceil(b_ms / frame_ms)))
            if i1 - i0 >= int(1200 / frame_ms):
                sl = frame_probs[i0:i1]
                # Find longest contiguous run of frames with prob < 0.15
                run = 0
                max_run = 0
                has_speech_before = False
                has_speech_after = False
                for p_val in sl:
                    if p_val >= 0.35:
                        if max_run >= int(1200 / frame_ms):
                            has_speech_after = True
                        has_speech_before = True
                        run = 0
                    elif p_val < 0.15 and has_speech_before:
                        run += 1
                        if run > max_run:
                            max_run = run
                if max_run >= int(1200 / frame_ms) and has_speech_after:
                    codes.append('STT_INTERNAL_SILENCE')
                    codes.append('STT_POSSIBLE_MISSING_SPEECH')

        if not codes:
            return None
        uniq = list(dict.fromkeys(codes))
        severe = any(c in ('STT_ABNORMAL_DURATION', 'STT_LOW_TEXT_DENSITY', 'STT_POSSIBLE_MISSING_SPEECH') for c in uniq)
        return {
            'cue_index': index,
            'start_ms': a_ms,
            'end_ms': b_ms,
            'dur_ms': dur_ms,
            'text': txt,
            'char_count': n_ch,
            'codes': uniq,
            'severe': severe,
            'reason': '; '.join(STT_ANOMALY_CATALOG.get(c, c) for c in uniq[:3]),
        }

    @classmethod
    def validate_cues(
        cls,
        cues: list[dict],
        frame_probs: Optional[np.ndarray] = None,
        frame_ms: float = 32.0,
    ) -> list[dict]:
        anomalies = []
        for i, c in enumerate(cues or []):
            nxt = cues[i + 1] if (i + 1 < len(cues)) else None
            a = cls.check_cue(c, index=i, frame_probs=frame_probs, frame_ms=frame_ms, next_cue=nxt)
            if a is not None:
                anomalies.append(a)
        return anomalies


def split_recovery_windows(
    start_ms: int,
    end_ms: int,
    total_dur_ms: int,
    max_window_ms: int = 9000,
    step_ms: int = 7500,
    pad_ms: int = 500,
) -> list[dict]:
    """Split a long recovery region (e.g. 25s abnormal clip) into overlapping 5-10s windows
    preserving exact absolute/decode timestamps (§10, §11)."""
    a = max(0, int(start_ms))
    b = min(total_dur_ms, int(end_ms))
    if b <= a:
        return []
    if (b - a) <= max_window_ms:
        dec_a = max(0, a - pad_ms)
        dec_b = min(total_dur_ms, b + pad_ms)
        return [{
            'absolute_start_ms': a,
            'absolute_end_ms': b,
            'decode_start_ms': dec_a,
            'decode_end_ms': dec_b,
            'overlap_before_ms': a - dec_a,
            'overlap_after_ms': dec_b - b,
        }]
    wins = []
    cur = a
    while cur < b:
        w_end = min(b, cur + max_window_ms)
        dec_a = max(0, cur - pad_ms)
        dec_b = min(total_dur_ms, w_end + pad_ms)
        wins.append({
            'absolute_start_ms': cur,
            'absolute_end_ms': w_end,
            'decode_start_ms': dec_a,
            'decode_end_ms': dec_b,
            'overlap_before_ms': cur - dec_a,
            'overlap_after_ms': dec_b - w_end,
        })
        if w_end >= b:
            break
        cur += step_ms
    return wins


# ── STEP 09 & 10: SMART MISSING SPEECH & ABNORMAL CUE RECOVERY (§08, §09, §10)
def find_missing_speech_regions(
    vad_regions: list[dict],
    cues: list[dict],
    total_dur_ms: int,
    min_uncovered_ms: int = 110,
    low_conf_thresh: float = 0.45,
    frame_probs: Optional[np.ndarray] = None,
    frame_ms: float = 32.0,
) -> list[dict]:
    """Compare Silero VAD speech map against Pass-1 cues to identify:
    - Abnormal/degenerate cues (e.g., 1 char stretching 25s -> NEVER allowed to mask VAD speech!)
    - Uncovered speech regions (including frame-0, video-end, and <650ms short utterances)
    - Low-confidence cues."""
    targets: list[dict] = []

    # 0. Detect abnormal cues FIRST so corrupt long clips NEVER mask real VAD speech (§08, §09!)
    anomalies = SubtitleQualityValidator.validate_cues(cues, frame_probs=frame_probs, frame_ms=frame_ms)
    abnormal_indices = {a['cue_index'] for a in anomalies if a.get('severe')}

    for a in anomalies:
        if a.get('severe'):
            targets.append({
                'start_ms': max(0, int(a['start_ms']) - 500),
                'end_ms': min(total_dur_ms, int(a['end_ms']) + 500),
                'raw_a': int(a['start_ms']),
                'raw_b': int(a['end_ms']),
                'kind': 'abnormal_cue',
                'cue_index': a['cue_index'],
                'codes': a['codes'],
                'reason': a['reason'],
                'windows': split_recovery_windows(a['start_ms'], a['end_ms'], total_dur_ms),
            })

    # Build covered intervals ONLY from healthy (non-abnormal) cues!
    covered = sorted(
        [
            (max(0, int(c['start_ms'])), min(total_dur_ms, int(c['end_ms'])))
            for idx, c in enumerate(cues)
            if c['end_ms'] > c['start_ms'] and idx not in abnormal_indices
        ],
        key=lambda x: x[0],
    )

    # 1. Subtract healthy covered intervals from each VAD speech region
    for reg in vad_regions:
        ra, rb = int(reg['start_ms']), int(reg['end_ms'])
        if rb - ra < min_uncovered_ms:
            continue
        rem = [(ra, rb)]
        for ca, cb in covered:
            if cb <= ra or ca >= rb:
                continue
            new_rem = []
            for xa, xb in rem:
                if cb <= xa or ca >= xb:
                    new_rem.append((xa, xb))
                else:
                    if ca > xa:
                        new_rem.append((xa, ca))
                    if cb < xb:
                        new_rem.append((cb, xb))
            rem = new_rem
            if not rem:
                break
        for xa, xb in rem:
            if xb - xa >= min_uncovered_ms:
                # Avoid duplicating a region already covered by an abnormal_cue target
                if any(t['kind'] == 'abnormal_cue' and t['raw_a'] <= xa and t['raw_b'] >= xb for t in targets):
                    continue
                targets.append({
                    'start_ms': max(0, xa - 300),
                    'end_ms': min(total_dur_ms, xb + 300),
                    'raw_a': xa,
                    'raw_b': xb,
                    'kind': 'uncovered_speech',
                    'vad_max_prob': reg.get('max_prob', 0.5),
                    'rms': reg.get('rms', 0.0),
                    'windows': split_recovery_windows(xa, xb, total_dur_ms),
                })

    # 2. Low-confidence existing healthy cues
    for idx, c in enumerate(cues):
        if idx in abnormal_indices:
            continue
        conf = c.get('confidence')
        if conf is not None and conf < low_conf_thresh:
            targets.append({
                'start_ms': max(0, int(c['start_ms']) - 300),
                'end_ms': min(total_dur_ms, int(c['end_ms']) + 300),
                'raw_a': int(c['start_ms']),
                'raw_b': int(c['end_ms']),
                'kind': 'low_confidence',
                'cue_index': idx,
                'orig_conf': conf,
            })

    # Deduplicate overlapping recovery targets so we never scan the same region twice
    targets.sort(key=lambda x: (x['start_ms'], x['end_ms']))
    merged: list[dict] = []
    for t in targets:
        if merged and t['kind'] == merged[-1]['kind'] == 'uncovered_speech' and t['start_ms'] <= merged[-1]['end_ms'] + 150:
            merged[-1]['end_ms'] = max(merged[-1]['end_ms'], t['end_ms'])
            merged[-1]['raw_b'] = max(merged[-1]['raw_b'], t['raw_b'])
            merged[-1]['vad_max_prob'] = max(merged[-1].get('vad_max_prob', 0), t.get('vad_max_prob', 0))
            merged[-1]['windows'] = split_recovery_windows(merged[-1]['raw_a'], merged[-1]['raw_b'], total_dur_ms)
        else:
            merged.append(t)
    return merged


# ── VERSIONED STT RESULT CACHE WITH ANOMALY GUARD (§17) ──────────────────────
STT_CACHE_VERSION = 'v8.0-smart-recovery'


class STTResultCache:
    """Stores verified STT results keyed by video fingerprint + stream + range + model + VAD config.
    NEVER caches results containing severe abnormal cues (e.g. 1-char over 25s) and supports bypass on re-scan."""

    def __init__(self, cache_dir: Optional[Path] = None):
        self.dir = Path(cache_dir) if cache_dir else (Path.home() / '.dm_editor' / 'stt_cache' / 'results')

    @staticmethod
    def make_key(src_file: str, stream_idx: int, start_ms: int, end_ms: int,
                 model_name: str, lang_code: str, vad_cfg: dict) -> str:
        try:
            st = Path(src_file).stat()
            fp = f'{Path(src_file).name}|{st.st_size}|{st.st_mtime_ns}'
        except Exception:
            fp = str(src_file)
        raw = json.dumps([
            STT_CACHE_VERSION, fp, int(stream_idx), int(start_ms), int(end_ms),
            str(model_name), str(lang_code),
            round(float(vad_cfg.get('threshold', 0.35)), 2),
            int(vad_cfg.get('min_speech_duration_ms', 80)),
            int(vad_cfg.get('min_silence_duration_ms', 180)),
        ], sort_keys=True)
        return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:20]

    def get(self, key: str, bypass: bool = False) -> Optional[dict]:
        if bypass:
            return None
        p = self.dir / f'res_{key}.json'
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
            cues = data.get('cues') or []
            # Refuse to return stale corrupt results with severe anomalies!
            if SubtitleQualityValidator.validate_cues(cues):
                if any(a.get('severe') for a in SubtitleQualityValidator.validate_cues(cues)):
                    return None
            return data
        except Exception:
            return None

    def put(self, key: str, cues: list[dict], detected_lang: str) -> bool:
        if not cues:
            return False
        # NEVER cache degenerate 1-char-over-25s results (§17)
        anoms = SubtitleQualityValidator.validate_cues(cues)
        if any(a.get('severe') for a in anoms):
            return False
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            p = self.dir / f'res_{key}.json'
            tmp = p.with_suffix('.tmp')
            tmp.write_text(json.dumps({'version': STT_CACHE_VERSION, 'lang': detected_lang, 'cues': cues}, ensure_ascii=False), encoding='utf-8')
            tmp.replace(p)
            return True
        except Exception:
            return False

    def invalidate(self, key: str) -> None:
        try:
            (self.dir / f'res_{key}.json').unlink(missing_ok=True)
        except Exception:
            pass


# ── HYBRID STT + OCR BOTTOM-BAND CHANGE DETECTOR (§14) ───────────────────────
def probe_hardsub_changes_in_region(video_path: str, start_ms: int, end_ms: int, sample_fps: float = 1.5) -> dict:
    """Lightweight offline hardsub change probe on bottom subtitle band (y: 72%..96%, ignoring top watermarks)
    ONLY on suspicious/abnormal STT regions. Returns estimated subtitle change count for cross-verification (§14)."""
    if not video_path or not Path(video_path).is_file() or end_ms <= start_ms + 500:
        return {'available': False, 'changes': 0}
    try:
        import cv2
        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return {'available': False, 'changes': 0}
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        step_ms = max(250, int(round(1000.0 / max(0.5, sample_fps))))
        prev_band = None
        changes = 0
        t = int(start_ms)
        while t < int(end_ms):
            cap.set(cv2.CAP_PROP_POS_MSEC, float(t))
            ok, frame = cap.read()
            if not ok or frame is None:
                break
            fh, fw = frame.shape[:2]
            # Strictly bottom subtitle band (excludes top-corner watermarks/logos!)
            band = frame[int(fh * 0.74):int(fh * 0.96), int(fw * 0.08):int(fw * 0.92)]
            gray = cv2.cvtColor(band, cv2.COLOR_BGR2GRAY)
            # High-contrast bright subtitle edge mask
            _, mask = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY)
            small = cv2.resize(mask, (128, 32), interpolation=cv2.INTER_AREA)
            if prev_band is not None:
                diff = float(np.mean(np.abs(small.astype(np.float32) - prev_band.astype(np.float32))))
                if diff >= 14.0:
                    changes += 1
            prev_band = small
            t += step_ms
        cap.release()
        return {'available': True, 'changes': changes, 'multi_subtitle_detected': changes >= 2}
    except Exception:
        return {'available': False, 'changes': 0}


# ── STEP 11: SMART CLEAN STT & SHORT DIALOGUE PROTECTION (§05, §11) ──────────
def smart_clean_stt_cues(
    raw_cues: list[dict],
    enabled: bool = True,
    protect_short: bool = True,
    protect_interjections: bool = True,
    deduplicate_overlap: bool = True,
    audio_f32: Optional[np.ndarray] = None,
    sr: int = 16000,
    frame_probs: Optional[np.ndarray] = None,
    frame_ms: float = 32.0,
) -> tuple[list[dict], dict]:
    """Non-destructive Smart Clean STT (§05, §11):
    - NEVER deletes a cue solely for short duration (0.1s–1.0s) or 1–2 characters.
    - Protects Vietnamese/Chinese/English interjections and real repetitions ("Không! Không! Không!").
    - Preserves same-word replies from different speakers.
    - Removes only invalid control chars/special tokens, overlap duplicates, and verified silence hallucinations.
    - Preserves `raw_text` for full auditability & restoration."""
    cleaned: list[dict] = []
    stats = {
        'removed_silence_hallucinations': 0,
        'removed_overlap_dups': 0,
        'protected_short_cues': 0,
        'protected_interjections': 0,
        'flagged_review': 0,
    }

    for item in raw_cues:
        raw_txt = str(item.get('text') or '')
        txt = raw_txt.strip()
        a_ms = int(item.get('start_ms', 0))
        b_ms = int(item.get('end_ms', a_ms))
        dur_ms = max(0, b_ms - a_ms)
        conf = item.get('confidence')
        spk = str(item.get('speaker_id') or '')
        status = str(item.get('status') or 'ok')
        reason = str(item.get('reason') or '')

        # Keep explicit unresolved speech-gap review markers (never hallucinate text!)
        if item.get('unresolved_speech_gap'):
            row = dict(item)
            row['raw_text'] = raw_txt
            row['status'] = 'review'
            row['reason'] = reason or 'Vùng có tiếng nói — cần nghe & nhập thủ công'
            cleaned.append(row)
            stats['flagged_review'] += 1
            continue

        if enabled:
            txt = SPECIAL_TOKEN_RE.sub('', txt)
            txt = CONTROL_CHAR_RE.sub('', txt)
            txt = re.sub(r'\s+', ' ', txt).strip()
            # Collapse only clearly broken 4+ punctuation spam (keep "..." ellipsis!)
            txt = re.sub(r'([,，!！?？])\1{2,}', r'\1', txt)
            txt = re.sub(r'([.。])\1{3,}', r'...', txt)

        if not txt:
            continue

        # Check acoustic evidence from Silero VAD + WAV RMS
        vad_max, vad_mean = query_vad_prob(frame_probs, frame_ms, a_ms, b_ms)
        rms = segment_rms(audio_f32, sr, a_ms, b_ms) if (audio_f32 is not None and len(audio_f32) > 0) else 0.05
        is_interj = protect_interjections and is_protected_interjection(txt)
        is_short = dur_ms < 1000

        if is_interj:
            stats['protected_interjections'] += 1
        if is_short:
            stats['protected_short_cues'] += 1

        # Overlap duplicate removal (from windowed chunk boundaries ONLY: >65% time overlap + identical norm text)
        norm = re.sub(r'[\s\W_]+', '', txt.lower())
        if enabled and deduplicate_overlap and cleaned and norm:
            prev = cleaned[-1]
            prev_norm = re.sub(r'[\s\W_]+', '', prev['text'].lower())
            ov = min(b_ms, prev['end_ms']) - max(a_ms, prev['start_ms'])
            min_d = max(1, min(dur_ms, prev['end_ms'] - prev['start_ms']))
            if norm == prev_norm and ov > 0 and (ov / float(min_d)) >= 0.65:
                # Keep the higher-confidence copy
                if (conf or 0.0) > (prev.get('confidence') or 0.0):
                    cleaned[-1]['text'] = txt
                    cleaned[-1]['confidence'] = conf
                stats['removed_overlap_dups'] += 1
                continue

        # Verified silence hallucination removal: ONLY remove if BOTH VAD < 0.12 AND RMS at noise floor AND known hallucination/low conf
        if enabled and frame_probs is not None and len(frame_probs) > 0:
            if vad_max < 0.12 and rms < 0.003 and (HALLUCINATION_RE.search(txt) or (conf is not None and conf < 0.30)):
                stats['removed_silence_hallucinations'] += 1
                continue

        # Non-destructive review flagging (NEVER delete meaningful dialogue!)
        if enabled and HALLUCINATION_RE.search(txt):
            status = 'review'
            reason = 'Nghi nhiễu / hallucination'
        elif enabled and cleaned and norm:
            prev = cleaned[-1]
            prev_norm = re.sub(r'[\s\W_]+', '', prev['text'].lower())
            prev_spk = str(prev.get('speaker_id') or '')
            same_speaker = (not spk or not prev_spk or spk == prev_spk)
            # Only flag consecutive duplicate if SAME speaker, NOT a protected interjection/real repeat, and low confidence or tiny gap
            if norm == prev_norm and same_speaker and (not is_interj) and dur_ms < 1800 and len(norm) >= 4:
                if conf is None or conf < 0.65:
                    status = 'review'
                    reason = 'Nghi lặp câu liền kề'

        if conf is not None and conf < 0.28 and status == 'ok':
            # Short interjections with strong VAD speech evidence stay 'ok' if conf >= 0.20
            if not (is_interj and vad_max >= 0.45 and conf >= 0.20):
                status = 'review'
                reason = f'Độ tin cậy thấp ({int(conf * 100)}%)'

        if item.get('overlap') and status == 'ok':
            status = 'review'
            reason = 'Chồng giọng (2+ nhân vật nói cùng lúc)'

        if is_short and (not protect_short) and dur_ms < 80 and status == 'ok':
            status = 'review'
            reason = 'Thời lượng rất ngắn'

        if status == 'review':
            stats['flagged_review'] += 1

        row = dict(item)
        row.update({
            'start_ms': a_ms,
            'end_ms': b_ms,
            'text': txt,
            'raw_text': raw_txt,
            'confidence': conf,
            'speaker_id': spk,
            'status': status,
            'reason': reason,
            'is_short': is_short,
            'is_interjection': is_interj,
            'vad_prob': round(vad_max, 3),
        })
        cleaned.append(row)

    return cleaned, stats


def pick_high_accuracy_fallback_model(current_model_name: str) -> Optional[dict]:
    """Return installed local faster-whisper-large-v3 path for Pass-3 recovery if different from current model."""
    cur = (current_model_name or '').lower()
    if 'large-v3' in cur and 'turbo' not in cur:
        return None
    for cand in ('faster-whisper-large-v3', 'whisper-large-v3-turbo'):
        if cand.lower() == cur:
            continue
        d = STT_WHISPER_ROOT / cand
        if (d / 'model.bin').is_file():
            return {'name': cand, 'path': str(d)}
    return None


# ── EMBEDDED SUBTITLE STREAM PROBE & EXTRACTION (§05) ────────────────────────
_TEXT_SUB_CODECS = frozenset({'subrip', 'srt', 'ass', 'ssa', 'webvtt', 'mov_text', 'text', 'tx3g'})
_BITMAP_SUB_CODECS = frozenset({'hdmv_pgs_subtitle', 'dvd_subtitle', 'dvb_subtitle', 'xsub'})


def probe_embedded_subtitles(video_path: str) -> dict:
    """Detect embedded subtitle streams in a video via ffprobe (text vs bitmap) (§05)."""
    p = Path(video_path)
    if not p.is_file():
        return {'has_text': False, 'has_bitmap': False, 'streams': []}
    try:
        import subprocess
        proc = subprocess.run(
            ['ffprobe', '-v', 'error', '-select_streams', 's', '-show_entries',
             'stream=index,codec_name:stream_tags=language,title', '-of', 'json', str(p)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
            errors='replace', timeout=12, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        if proc.returncode != 0:
            return {'has_text': False, 'has_bitmap': False, 'streams': []}
        data = json.loads(proc.stdout or '{}')
        streams = []
        for idx, s in enumerate(data.get('streams') or []):
            codec = str(s.get('codec_name') or '').lower()
            tags = s.get('tags') or {}
            kind = 'text' if codec in _TEXT_SUB_CODECS else ('bitmap' if codec in _BITMAP_SUB_CODECS else 'other')
            streams.append({
                'sub_idx': idx,
                'stream_idx': s.get('index', idx),
                'codec': codec,
                'kind': kind,
                'lang': str(tags.get('language') or ''),
                'title': str(tags.get('title') or ''),
            })
        text_streams = [x for x in streams if x['kind'] == 'text']
        return {
            'has_text': bool(text_streams),
            'has_bitmap': any(x['kind'] == 'bitmap' for x in streams),
            'text_streams': text_streams,
            'streams': streams,
        }
    except Exception:
        return {'has_text': False, 'has_bitmap': False, 'text_streams': [], 'streams': []}


def _parse_srt_ms(ts: str) -> int:
    m = re.match(r'(\d+):(\d+):(\d+)[,.](\d+)', ts.strip())
    if not m:
        return 0
    hh, mm, ss, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4).ljust(3, '0')[:3])
    return ((hh * 3600 + mm * 60 + ss) * 1000) + ms


def extract_embedded_subtitles(video_path: str, sub_idx: int = 0) -> list[dict]:
    """Extract embedded text subtitle stream directly as exact cues preserving original text & timing (§05)."""
    import subprocess
    proc = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(video_path),
         '-map', f'0:s:{int(sub_idx)}', '-f', 'srt', 'pipe:1'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8',
        errors='replace', timeout=30, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    if proc.returncode != 0 or not (proc.stdout or '').strip():
        return []
    blocks = re.split(r'\r?\n\r?\n+', proc.stdout.strip())
    cues = []
    for blk in blocks:
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        ts_i = next((i for i, ln in enumerate(lines) if '-->' in ln), -1)
        if ts_i < 0 or ts_i + 1 >= len(lines):
            continue
        left, right = lines[ts_i].split('-->', 1)
        a_ms = _parse_srt_ms(left)
        b_ms = _parse_srt_ms(right.split()[0])
        txt = re.sub(r'<[^>]+>', '', '\n'.join(lines[ts_i + 1:])).strip()
        if b_ms > a_ms and txt:
            cues.append({
                'start_ms': a_ms, 'end_ms': b_ms, 'text': txt, 'raw_text': txt,
                'confidence': 1.0, 'status': 'ok', 'reason': '',
                'speaker_id': 'SPEAKER_01', 'source_kind': 'embedded_sub', 'words': [],
            })
    return cues


# ── OFFLINE HARDSUB OCR EXTRACTOR (RAPIDOCR ONNX §09) ────────────────────────
_RAPIDOCR_INST = None


def _get_rapidocr():
    global _RAPIDOCR_INST
    if _RAPIDOCR_INST is not None:
        return _RAPIDOCR_INST
    from rapidocr_onnxruntime import RapidOCR
    zh_dir = MODELS_ROOT / 'ocr' / 'rapidocr-zh'
    det = zh_dir / 'ch_PP-OCRv4_det_infer.onnx'
    rec = zh_dir / 'ch_PP-OCRv4_rec_infer.onnx'
    cls_m = zh_dir / 'ch_ppocr_mobile_v2.0_cls_infer.onnx'
    if det.is_file() and rec.is_file():
        _RAPIDOCR_INST = RapidOCR(det_model_path=str(det), rec_model_path=str(rec), cls_model_path=str(cls_m) if cls_m.is_file() else None)
    else:
        _RAPIDOCR_INST = RapidOCR()
    return _RAPIDOCR_INST


def compute_video_id(video_path: str) -> str:
    """Stable unique video_id derived from canonical path + size + mtime so stale cache/workers
    from a previous video can NEVER bleed into a newly opened video (§01 #5, #19, §04)."""
    p = Path(video_path or '')
    try:
        st = p.stat()
        raw = f'{p.resolve()}|{st.st_size}|{st.st_mtime_ns}'
    except Exception:
        raw = str(p)
    return hashlib.sha256(raw.encode('utf-8', errors='replace')).hexdigest()[:16]


def detect_subtitle_roi_band(video_path: str, start_ms: int = 0, end_ms: int = 0) -> tuple[float, float, float, float]:
    """Auto-detect the real subtitle ROI band (x0, x1, y0, y1) in normalized [0..1] coords (§06).
    Supports 9:16 vertical (prioritizing X 4%–96%, Y 58%–76% like S01E117_DM.mp4), 16:9 horizontal,
    1:1 square, letterboxed, and mid-screen subtitles while ignoring static watermarks."""
    import cv2
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return (0.04, 0.96, 0.72, 0.96)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    dur_ms = int(round((total_frames / max(1.0, fps)) * 1000.0)) if total_frames > 0 else 0
    is_vertical = (h > w and w > 0)

    # Candidate bands (x0, x1, y0, y1): vertical videos prioritize Y 58%-76% (covers 60%-74%)
    if is_vertical:
        candidates = [
            (0.04, 0.96, 0.58, 0.76),  # Primary vertical subtitle band (§06: X 4-96%, Y 60-74%)
            (0.04, 0.96, 0.74, 0.94),  # Lower vertical band
            (0.04, 0.96, 0.42, 0.60),  # Mid-screen vertical band
        ]
    else:
        candidates = [
            (0.05, 0.95, 0.72, 0.96),  # Primary horizontal bottom band
            (0.05, 0.95, 0.55, 0.76),  # Raised / letterboxed horizontal band
            (0.05, 0.95, 0.35, 0.56),  # Mid-screen horizontal band
        ]

    a_lim = max(0, int(start_ms))
    b_lim = int(end_ms) if end_ms > a_lim else dur_ms
    if b_lim <= a_lim:
        cap.release()
        return candidates[0]

    try:
        ocr = _get_rapidocr()
    except Exception:
        cap.release()
        return candidates[0]

    n_probes = 6
    step = max(300, (b_lim - a_lim) // (n_probes + 1))
    scores = {idx: {'hits': 0, 'unique_texts': set()} for idx in range(len(candidates))}
    for k in range(1, n_probes + 1):
        t = min(b_lim - 100, a_lim + k * step)
        cap.set(cv2.CAP_PROP_POS_MSEC, float(t))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        fh, fw = frame.shape[:2]
        for idx, (x0, x1, y0, y1) in enumerate(candidates):
            crop = frame[int(fh * y0):int(fh * y1), int(fw * x0):int(fw * x1)]
            if crop.size == 0:
                continue
            try:
                res, _ = ocr(crop)
            except Exception:
                res = None
            lines = [str(r[1]).strip() for r in (res or []) if len(r) >= 3 and float(r[2]) >= 0.65 and str(r[1]).strip()]
            txt = ' '.join(lines).strip()
            if txt:
                scores[idx]['hits'] += 1
                scores[idx]['unique_texts'].add(re.sub(r'\s+', '', txt))
    cap.release()

    # Best band = highest number of CHANGING text states (static watermark has <=1 unique text!)
    best_idx = 0
    best_score = -1
    for idx, sc in scores.items():
        uniq_n = len(sc['unique_texts'])
        # Strongly reward changing text states (real subtitles change over time; watermarks stay static)
        val = (uniq_n * 3) + sc['hits'] if uniq_n >= 2 else (sc['hits'] if uniq_n == 1 else 0)
        if val > best_score:
            best_score = val
            best_idx = idx
    return candidates[best_idx]


def extract_hardsub_ocr_cues(
    video_path: str,
    start_ms: int = 0,
    end_ms: int = 0,
    sample_fps: float = 5.0,
    roi_band: Optional[tuple[float, float, float, float]] = None,
    refine_boundaries: bool = True,
    cancel_ev: Optional[threading.Event] = None,
    on_progress: Optional[Callable[[int, int], None]] = None,
) -> list[dict]:
    """Smart Auto-ROI hardsub OCR extractor (§06):
    - Auto-detects subtitle band (9:16 vertical X 4-96% Y 58-76%, 16:9 bottom/mid, 1:1 square).
    - Skips OCR inference on unchanged frames (fast!).
    - Selects sharpest frame (Laplacian variance) per subtitle state.
    - Filters static watermarks/logos (text repeated unchanged across >65% of duration).
    - Optionally refines state transitions down to frame grid (~40ms at 25 FPS)."""
    import cv2
    ocr = _get_rapidocr()
    band_coords = roi_band or detect_subtitle_roi_band(video_path, start_ms=start_ms, end_ms=end_ms)
    x0, x1, y0, y1 = band_coords

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    frame_step_ms = max(25, int(round(1000.0 / max(10.0, fps))))
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    dur_ms = int(round((total_frames / max(1.0, fps)) * 1000.0)) if total_frames > 0 else 0
    a_lim = max(0, int(start_ms))
    b_lim = int(end_ms) if end_ms > a_lim else dur_ms
    if b_lim <= a_lim:
        cap.release()
        return []

    step_ms = max(80, int(round(1000.0 / max(1.0, sample_fps))))
    prev_small = None
    last_text = ''
    last_conf = 0.0
    cues: list[dict] = []
    cur_cue = None
    cur_best_sharp = -1.0
    text_sample_counts: dict[str, int] = {}
    total_samples = 0

    def _read_crop(ts_ms: float):
        cap.set(cv2.CAP_PROP_POS_MSEC, float(ts_ms))
        ok, frame = cap.read()
        if not ok or frame is None:
            return None, None, 0.0
        fh, fw = frame.shape[:2]
        crop = frame[int(fh * y0):int(fh * y1), int(fw * x0):int(fw * x1)]
        if crop.size == 0:
            return None, None, 0.0
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        _, mask = cv2.threshold(gray, 190, 255, cv2.THRESH_BINARY)
        small = cv2.resize(mask, (128, 32), interpolation=cv2.INTER_AREA)
        return crop, small, sharp

    def _ocr_crop(crop):
        res, _ = ocr(crop)
        valid = [(str(r[1]).strip(), float(r[2])) for r in (res or []) if len(r) >= 3 and float(r[2]) >= 0.60 and str(r[1]).strip()]
        if not valid:
            return '', 0.0
        txt = ' '.join(v[0] for v in valid).strip()
        avg_c = sum(v[1] for v in valid) / len(valid)
        return txt, round(avg_c, 3)

    t = a_lim
    while t < b_lim:
        if cancel_ev is not None and cancel_ev.is_set():
            break
        crop, small, sharp = _read_crop(t)
        if crop is None:
            break
        total_samples += 1
        changed = (prev_small is None) or (float(np.mean(np.abs(small.astype(np.float32) - prev_small.astype(np.float32)))) >= 6.5)
        if changed:
            prev_small = small
            txt, conf = _ocr_crop(crop)
            last_text, last_conf = txt, conf
            cur_best_sharp = sharp
        else:
            txt, conf = last_text, last_conf
            # If this frame is significantly sharper for an uncertain OCR cue, re-OCR once for sharper text (§06)
            if cur_cue is not None and last_conf < 0.85 and sharp > cur_best_sharp * 1.35:
                nt, nc = _ocr_crop(crop)
                if nt and nc > last_conf:
                    txt, conf = nt, nc
                    last_text, last_conf = nt, nc
                    cur_best_sharp = sharp
                    cur_cue['text'] = nt
                    cur_cue['raw_text'] = nt
                    cur_cue['raw_ocr_text'] = nt
                    cur_cue['confidence'] = nc

        norm_t = re.sub(r'\s+', '', txt)
        if norm_t:
            text_sample_counts[norm_t] = text_sample_counts.get(norm_t, 0) + 1
            if cur_cue is not None and re.sub(r'\s+', '', cur_cue['text']) == norm_t:
                cur_cue['end_ms'] = min(b_lim, t + step_ms)
            else:
                if cur_cue is not None:
                    cues.append(cur_cue)
                # Fine boundary refinement on transition (40ms grid at 25 FPS) (§06)
                exact_start = t
                if refine_boundaries and t > a_lim and step_ms > frame_step_ms * 2:
                    lo, hi = max(a_lim, t - step_ms), t
                    while hi - lo > frame_step_ms:
                        mid = (lo + hi) // 2
                        mc, _, _ = _read_crop(mid)
                        if mc is None:
                            break
                        mt, _ = _ocr_crop(mc)
                        if re.sub(r'\s+', '', mt) == norm_t:
                            hi = mid
                        else:
                            lo = mid
                    exact_start = hi
                cur_cue = {
                    'start_ms': exact_start, 'end_ms': min(b_lim, t + step_ms),
                    'text': txt, 'raw_text': txt, 'raw_ocr_text': txt,
                    'confidence': conf or 0.88, 'status': 'ok', 'reason': '',
                    'speaker_id': 'SPEAKER_01', 'source_kind': 'ocr', 'words': [],
                    'roi_band': list(band_coords),
                }
        else:
            if cur_cue is not None:
                cues.append(cur_cue)
                cur_cue = None

        if on_progress is not None:
            on_progress(t - a_lim, b_lim - a_lim)
        t += step_ms

    if cur_cue is not None:
        cues.append(cur_cue)
    cap.release()

    # Filter out static watermarks / channel logos appearing unchanged > 65% of all samples (§06)
    if total_samples >= 8 and cues:
        watermarks = {k for k, cnt in text_sample_counts.items() if (cnt / float(total_samples)) > 0.65}
        if watermarks:
            cues = [c for c in cues if re.sub(r'\s+', '', c['text']) not in watermarks]

    return cues


# ── INTELLIGENT ASR + OCR CROSS-VERIFICATION & FUSION (§04, §07) ─────────────
_ZH_NEG_CHARS = frozenset({'不', '没', '别', '无', '非', '未', '莫'})
_DIGIT_OR_ZH_NUM_RE = re.compile(r'[\d一二两三四五六七八九十百千万]+')


def _text_similarity_ratio(a: str, b: str) -> float:
    sa = re.sub(r'[\s\W_]+', '', (a or '').lower())
    sb = re.sub(r'[\s\W_]+', '', (b or '').lower())
    if not sa or not sb:
        return 0.0
    if sa == sb:
        return 1.0
    from difflib import SequenceMatcher
    return SequenceMatcher(None, sa, sb).ratio()


def fuse_asr_and_ocr_cues(
    asr_cues: list[dict],
    ocr_cues: list[dict],
    fusion_mode: str = 'hybrid',
) -> tuple[list[dict], list[dict]]:
    """Cross-verify ASR & OCR cues supporting 1-to-many and many-to-1 matching (§07).
    Modes:
      - 'hybrid' (default): agree -> confirm; conflict on numbers/negations/meaning -> flag review;
                            OCR-only region -> return in ocr_missing_asr_regions for 1.5s padded re-scan.
      - 'asr_first': prioritize spoken ASR dialogue, attach OCR reference.
      - 'ocr_first': prioritize on-screen OCR text when OCR is high-confidence.
    Returns (fused_cues, ocr_missing_asr_regions)."""
    fused = [dict(c) for c in (asr_cues or [])]
    if not ocr_cues:
        for c in fused:
            c.setdefault('raw_asr_text', c.get('text', ''))
            c.setdefault('raw_ocr_text', '')
            c.setdefault('verified_source_text', c.get('text', ''))
            c.setdefault('ocr_match_status', 'asr_only')
        return fused, []

    used_ocr = set()
    for c in fused:
        ca, cb = int(c.get('start_ms', 0)), int(c.get('end_ms', 0))
        asr_txt = (c.get('text') or '').strip()
        c['raw_asr_text'] = asr_txt
        matched_ocr = []
        c_dur = max(1, cb - ca)
        for oi, oc in enumerate(ocr_cues):
            oa, ob = int(oc.get('start_ms', 0)), int(oc.get('end_ms', 0))
            ov = min(cb, ob) - max(ca, oa)
            o_dur = max(1, ob - oa)
            min_dur = min(c_dur, o_dur)
            # Require significant temporal overlap (>=35% of shorter cue or >=250ms) so adjacent sentences NEVER bleed (§06)
            if ov >= 250 or (ov >= 100 and (ov / float(min_dur)) >= 0.35):
                matched_ocr.append((oi, oc, ov))
                used_ocr.add(oi)
        if not matched_ocr:
            c['raw_ocr_text'] = ''
            c['verified_source_text'] = asr_txt
            c['ocr_match_status'] = 'asr_only'
            continue

        matched_ocr.sort(key=lambda x: int(x[1].get('start_ms', 0)))
        ocr_txt = ' '.join((oc.get('text') or '').strip() for _, oc, _ in matched_ocr).strip()
        c['raw_ocr_text'] = ocr_txt
        asr_cjk = is_cjk_text(asr_txt)
        ocr_cjk = is_cjk_text(ocr_txt)
        if asr_txt and ocr_txt and (asr_cjk != ocr_cjk):
            # Language mismatch between audio and on-screen subtitle (§04) — NEVER mix them!
            c['ocr_match_status'] = 'lang_mismatch'
            c['verified_source_text'] = ocr_txt if fusion_mode == 'ocr_first' else asr_txt
            c['status'] = 'review'
            c['reason'] = 'Lệch ngôn ngữ giữa âm thanh (STT) và phụ đề cứng (OCR)'
            continue

        sim = _text_similarity_ratio(asr_txt, ocr_txt)
        asr_neg = any(ch in asr_txt for ch in _ZH_NEG_CHARS)
        ocr_neg = any(ch in ocr_txt for ch in _ZH_NEG_CHARS)
        asr_nums = set(_DIGIT_OR_ZH_NUM_RE.findall(asr_txt))
        ocr_nums = set(_DIGIT_OR_ZH_NUM_RE.findall(ocr_txt))
        critical_conflict = (asr_neg != ocr_neg) or (bool(asr_nums or ocr_nums) and asr_nums != ocr_nums)

        if sim >= 0.72 and not critical_conflict:
            c['ocr_match_status'] = 'agreed'
            c['verified_source_text'] = ocr_txt if fusion_mode == 'ocr_first' else asr_txt
            if fusion_mode == 'ocr_first' and ocr_txt:
                c['text'] = ocr_txt
                c['source_kind'] = 'hybrid'
        elif fusion_mode == 'ocr_first' and ocr_txt:
            c['ocr_match_status'] = 'ocr_preferred'
            c['verified_source_text'] = ocr_txt
            c['text'] = ocr_txt
            c['source_kind'] = 'hybrid'
        elif fusion_mode == 'asr_first':
            c['ocr_match_status'] = 'asr_preferred'
            c['verified_source_text'] = asr_txt
        else:
            c['ocr_match_status'] = 'conflict'
            c['verified_source_text'] = asr_txt
            if critical_conflict or sim < 0.35:
                c['status'] = 'review'
                c['reason'] = 'ASR và OCR khác biệt (tên riêng / số lượng / phủ định) — cần đối chiếu'

    # Regions where OCR clearly detected on-screen subtitle text but ASR missed it (§05, §07)
    ocr_missing_asr = []
    for oi, oc in enumerate(ocr_cues):
        if oi not in used_ocr and (oc.get('text') or '').strip():
            ocr_missing_asr.append({
                'start_ms': int(oc['start_ms']),
                'end_ms': int(oc['end_ms']),
                'ocr_text': oc['text'].strip(),
                'kind': 'ocr_missing_asr',
            })
    return fused, ocr_missing_asr


def normalize_stt_segment_schema(
    cue: dict,
    *,
    video_id: str = '',
    index_no: int = 1,
    source_language: str = 'auto',
    model_used: str = '',
    revision: int = 1,
) -> dict:
    """Ensure every STT segment carries the full §04 structured data contract."""
    a_ms = int(cue.get('tl_a', cue.get('start_ms', cue.get('a', 0))))
    b_ms = int(cue.get('tl_b', cue.get('end_ms', cue.get('b', a_ms))))
    raw_asr = str(cue.get('raw_asr_text', cue.get('raw_text', cue.get('text', ''))))
    raw_ocr = str(cue.get('raw_ocr_text', ''))
    ver_src = str(cue.get('verified_source_text', cue.get('text', raw_asr)))
    out = dict(cue)
    out.update({
        'segment_id': cue.get('segment_id') or f'{video_id or "vid"}_{index_no:04d}_{a_ms}',
        'video_id': video_id,
        'start_time': a_ms,
        'end_time': b_ms,
        'source_language': source_language,
        'raw_asr_text': raw_asr,
        'raw_ocr_text': raw_ocr,
        'verified_source_text': ver_src,
        'translated_text': str(cue.get('translated_text', '')),
        'speaker_id': cue.get('speaker_id') or 'SPEAKER_01',
        'confidence': cue.get('confidence'),
        'model_used': model_used or cue.get('model_used', ''),
        'review_status': cue.get('status', cue.get('stt_status', 'ok')),
        'manual_edited': bool(cue.get('manual', cue.get('manual_edited', False))),
        'revision': int(revision),
    })
    return out


# ── REAL QWEN3-ASR LOCAL BACKEND ADAPTER (§02) ────────────────────────────────
def discover_qwen3_asr_models() -> list[dict]:
    """Inspect models/stt_qwen for real Qwen3-ASR-1.7B / 0.6B weights + real qwen_asr package (NEVER fakes with Ollama!)."""
    import importlib.util as _ilu
    has_pkg = (_ilu.find_spec('qwen_asr') is not None)
    q_root = MODELS_ROOT / 'stt_qwen'
    out = []
    for name, desc in (
        ('Qwen3-ASR-1.7B', 'Chính xác cao • Qwen3-ASR 1.7B'),
        ('Qwen3-ASR-0.6B', 'Tốc độ cao • Qwen3-ASR 0.6B'),
    ):
        d = q_root / name
        has_w = d.is_dir() and any(d.glob('*.safetensors'))
        if has_pkg and has_w:
            status = 'Sẵn sàng'
            ready = True
        elif not has_w:
            status = 'Chưa tải model (vào Trung tâm hệ thống → Tải)'
            ready = False
        else:
            status = 'Thiếu gói qwen-asr'
            ready = False
        out.append({
            'label': f'{name} • {desc}  ({status})',
            'name': name,
            'path': str(d),
            'backend': 'Qwen3-ASR (Local)',
            'status': status,
            'ready': ready,
        })
    return out


# ── UNIFIED STT STATE SUMMARY (§14) ──────────────────────────────────────────
def build_unified_stt_summary(cues: list[dict], vad_regions=0, uncovered_regions: int = 0,
                              recovered_regions: int = 0, duplicates_removed: int = 0,
                              requested_model: str = '', actual_model: str = '',
                              elapsed_s: float = 0.0, total_dur_ms: int = 0,
                              uncovered_list: Optional[list] = None,
                              recovered_count: Optional[int] = None,
                              model_name: str = '') -> dict:
    """Single source of truth for ALL STT UI counters so badge, stats bar, and summary card never disagree (§14)."""
    tot = len(cues or [])
    rev = sum(1 for c in (cues or []) if c.get('stt_status', c.get('status')) == 'review')
    man = sum(1 for c in (cues or []) if c.get('manual'))
    valid = max(0, tot - rev)
    sh1 = sum(1 for c in (cues or []) if (int(c.get('tl_b', c.get('b', c.get('end_ms', 0)))) - int(c.get('tl_a', c.get('a', c.get('start_ms', 0))))) < 1000)
    sh05 = sum(1 for c in (cues or []) if (int(c.get('tl_b', c.get('b', c.get('end_ms', 0)))) - int(c.get('tl_a', c.get('a', c.get('start_ms', 0))))) < 500)
    spks = len({(c.get('speaker_id') or c.get('role') or '') for c in (cues or []) if str(c.get('speaker_id') or c.get('role') or '').startswith('SPEAKER_0')})
    vad_n = len(vad_regions) if isinstance(vad_regions, (list, tuple)) else int(vad_regions or 0)
    unc_n = len(uncovered_list) if uncovered_list is not None else int(uncovered_regions or 0)
    rec_n = int(recovered_count) if recovered_count is not None else int(recovered_regions or 0)
    act_m = actual_model or model_name or requested_model
    has_issues = (rev > 0) or (unc_n > 0)
    headline = ('Đã xử lý xong — Còn nội dung cần kiểm tra' if has_issues else '✓ Hoàn tất thành công')
    return {
        'total_cues': tot,
        'valid_cues': valid,
        'review_cues': rev,
        'manual_cues': man,
        'vad_regions': vad_n,
        'uncovered_regions': unc_n,
        'recovered_regions': rec_n,
        'recovered_count': rec_n,
        'unrecovered_regions': unc_n,
        'duplicates_removed': int(duplicates_removed),
        'short_under_1s': sh1,
        'short_under_05s': sh05,
        'speaker_count': spks,
        'requested_model': requested_model or act_m,
        'actual_model': act_m,
        'model_name': act_m,
        'elapsed_s': round(float(elapsed_s), 2),
        'total_dur_ms': int(total_dur_ms),
        'has_issues': has_issues,
        'status_headline': headline,
        'status_label': headline,
    }
