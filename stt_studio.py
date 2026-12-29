"""TunVN • Manual Speech-to-Text (STT) Engine & 3-Zone Dialog.
Real 6-step pipeline (Probe -> Prepare Audio/Model -> STT -> Clean STT -> Timecode Align -> Timeline Commit).
Supports Faster-Whisper (CTranslate2 local), FunASR/SenseVoice (local), and explicit OpenAI Whisper API.
Writes independent unlocked Subtitle Clips directly to Timeline via Studio's Undo/Redo without auto-translate/TTS/render."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk

import ai_runtime_core as AIR
import smart_stt_engine as SSE
import studio_core as C
from studio_core import L, E, TRACKS, clip
import wave

import version_info
MODELS_ROOT = version_info.get_models_root()
STT_CACHE_DIR = Path.home() / '.dm_editor' / 'stt_cache'
STT_PREFS_PATH = Path.home() / '.dm_editor' / 'stt_prefs.json'

_MODEL_CACHE = {}  # legacy dict alias synced with AIR.GLOBAL_MODELS
SPEED_MODES = ('Nhanh', 'Cân bằng', 'Chính xác cao')

SOURCE_MODES = (
    'Tự động thông minh',
    'Nhận diện giọng nói (STT)',
    'Đọc phụ đề cứng (OCR)',
    'Kết hợp OCR và STT',
    'Đọc Track phụ đề có sẵn trong video',
)

LANGUAGES = [
    ('Tự động phát hiện (Auto)', 'auto'),
    ('Tiếng Trung (zh)', 'zh'),
    ('Tiếng Việt (vi)', 'vi'),
    ('Tiếng Anh (en)', 'en'),
    ('Tiếng Nhật (ja)', 'ja'),
    ('Tiếng Hàn (ko)', 'ko'),
]

ENGINES = (
    'Faster-Whisper (Local)',
    'Qwen3-ASR (Local)',
    'FunASR / SenseVoice (Local)',
    'Google Gemini Transcribe (Cloud)',
    'OpenAI Speech-to-Text (Cloud)',
)

SCOPES = (
    'Toàn bộ video',
    'Clip đang chọn',
    'Các clip đang chọn',
    'Vùng In/Out',
    'Khoảng thời gian tùy chỉnh',
)

CONFLICT_MODES = (
    'Quét toàn bộ và tự động sửa lỗi',
    'Chỉ bổ sung các đoạn chưa có phụ đề',
    'Thay thế phụ đề trong phạm vi đã chọn',
    'Tạo Track mới để giữ bản cũ',
)

FUSION_MODES = (
    'Kết hợp thông minh (ASR + OCR)',
    'Bám sát lời thoại (ASR)',
    'Bám sát phụ đề gốc trên hình (OCR)',
)

HALLUCINATION_RE = re.compile(
    r'(?i)(amara\.org|subtitles?\s+by|transcribed\s+by|www\.|https?://|订阅|点赞|感谢观看|字幕组|请不吝点赞)'
)
SPECIAL_TOKEN_RE = re.compile(r'<\|[^|]+\|>')


def load_stt_prefs():
    default = {
        'source_mode': SOURCE_MODES[0],
        'language': 'Tự động phát hiện (Auto)',
        'engine': 'Faster-Whisper (Local)',
        'model': '',
        'device': 'Auto (GPU/CPU)',
        'speed_mode': 'Cân bằng',
        'target_track': 'S1',
        'conflict_mode': CONFLICT_MODES[0],
        'clean_stt': True,
        'protect_manual': True,
        'short_dialogue': True,
        'word_timestamps': True,
        'smart_segmentation': True,
        'missing_speech_recovery': True,
        'protect_interjections': True,
        'deduplicate': True,
        'check_timestamps': True,
        'speaker_diarization': False,
        'speaker_mode': SSE.SPEAKER_MODES[0],
        'audio_optimize': True,
        'ocr_crosscheck': True,
        'fusion_mode': FUSION_MODES[0],
        'pass3_high_acc': False,
        'vad_threshold': 0.35,
        'min_speech_ms': 80,
        'min_silence_ms': 180,
        'speech_pad_ms': 200,
        'max_chars_vi': 38,
        'max_chars_cjk': 14,
        'target_cps_vi': 18,
        'auto_update_timeline': True,
        'notify_result': True,
        'save_default': False,
        'auto_close': False,
    }
    try:
        raw = json.loads(STT_PREFS_PATH.read_text(encoding='utf8'))
        if isinstance(raw, dict):
            default.update({k: raw[k] for k in default if k in raw})
    except Exception:
        pass
    return default


def save_stt_prefs(prefs):
    STT_PREFS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STT_PREFS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(prefs, ensure_ascii=False, indent=2), encoding='utf8')
    tmp.replace(STT_PREFS_PATH)


def discover_models(engine_name, ui=None, force_refresh=False):
    """Return list of dicts: {label, name, path, backend, status, ready} for the real installed models.
    Uses 30s TTL cache in AIR.GLOBAL_CACHE so opening/switching tabs never re-scans disk repeatedly."""
    cache_key = f'stt_models:{engine_name}'
    if not force_refresh:
        cached = AIR.GLOBAL_CACHE.get(cache_key)
        if cached is not None:
            return [dict(x) for x in cached]
    import importlib.util as _ilu
    out = []
    if engine_name == 'Faster-Whisper (Local)':
        has_pkg = (_ilu.find_spec('faster_whisper') is not None)
        root = MODELS_ROOT / 'stt_whisper'
        catalog = {
            'whisper-large-v3-turbo': (0, 'Khuyên dùng • Nhanh & Chính xác nhất'),
            'faster-whisper-large-v3': (1, 'Chính xác cao nhất • Phim dài'),
            'faster-whisper-medium': (2, 'Cân bằng tốc độ & độ chính xác'),
            'faster-whisper-small': (3, 'Nhẹ, mượt trên cả CPU & GPU'),
            'faster-whisper-base': (4, 'Siêu nhanh, rất nhẹ máy'),
            'faster-whisper-tiny': (5, 'Tốc độ tối đa • Bóc nháp'),
            'kotoba-whisper-v2': (6, 'Chuyên tiếng Nhật (JP)'),
        }
        if root.is_dir():
            dirs = [d for d in root.iterdir() if d.is_dir()]
            dirs.sort(key=lambda d: (catalog.get(d.name, (99, ''))[0], d.name))
            for d in dirs:
                has_bin = (d / 'model.bin').is_file()
                status = 'Sẵn sàng' if (has_pkg and has_bin) else ('Thiếu gói faster-whisper' if not has_pkg else 'Chưa tải model')
                desc = catalog.get(d.name, (99, ''))[1]
                tag = f' • {desc}' if desc else ''
                out.append({
                    'label': f'{d.name}{tag}  ({status})',
                    'name': d.name,
                    'path': str(d),
                    'backend': 'Faster-Whisper / CTranslate2',
                    'status': status,
                    'ready': bool(has_pkg and has_bin),
                })
        if not out:
            out.append({'label': '(Chưa có model trong models/stt_whisper)', 'name': '', 'path': '', 'backend': 'Faster-Whisper', 'status': 'Chưa tải model', 'ready': False})
    elif engine_name == 'Qwen3-ASR (Local)':
        out = SSE.discover_qwen3_asr_models()
    elif engine_name == 'FunASR / SenseVoice (Local)':
        has_pkg = (_ilu.find_spec('funasr') is not None)
        root = MODELS_ROOT / 'stt_funasr'
        for name, desc in [('funasr-paraformer-zh', 'Paraformer ZH (Tiếng Trung)'), ('funasr-sensevoice', 'SenseVoice Multilingual')]:
            d = root / name
            has_pt = d.is_dir() and ((d / 'model.pt').is_file() or (d / 'model' / 'model.pt').is_file() or any(d.rglob('model.pt')))
            status = 'Sẵn sàng' if (has_pkg and has_pt) else ('Thiếu gói funasr' if not has_pkg else 'Chưa tải model')
            out.append({
                'label': f'{desc} · {name}  ({status})',
                'name': name,
                'path': str(d / 'model') if (d / 'model').is_dir() else str(d),
                'backend': 'FunASR / PyTorch',
                'status': status,
                'ready': bool(has_pkg and has_pt),
            })
    elif engine_name == 'Google Gemini Transcribe (Cloud)':
        import gemini_provider as GP
        key = ''
        if ui is not None and hasattr(ui, 'gemini'):
            key = ui.gemini._api_key
        if not key:
            key, _ = GP.GeminiKeyStore.load_key()
        ready = bool(key.strip())
        status = 'Sẵn sàng' if ready else 'Thiếu cấu hình (Google API Key)'
        reg = ui.gemini_registry if (ui is not None and hasattr(ui, 'gemini_registry')) else GP.GeminiModelRegistry()
        for info in reg.models_for_task('stt'):
            out.append({
                'label': f"{info['id']}  ({status})",
                'name': info['id'],
                'path': info['id'],
                'backend': 'Google Gemini API (v1beta)',
                'status': status,
                'ready': ready,
            })
    else:
        key = ''
        if ui is not None:
            key = ui.keys.get('OpenAI', '') or os.getenv('OPENAI_API_KEY', '')
        ready = bool(key.strip())
        status = 'Sẵn sàng' if ready else 'Thiếu cấu hình (API Key)'
        for mname in ('whisper-1', 'gpt-4o-mini-transcribe'):
            out.append({
                'label': f'OpenAI {mname}  ({status})',
                'name': mname,
                'path': mname,
                'backend': 'OpenAI Speech-to-Text API',
                'status': status,
                'ready': ready,
            })
    AIR.GLOBAL_CACHE.set(cache_key, [dict(x) for x in out], ttl_s=30.0)
    return out


def probe_audio_metadata(path, force_refresh=False):
    """Probe exact media audio streams via ffprobe with mtime+size TTL cache (never re-runs ffprobe per tab open)."""
    p = Path(path)
    if not p.is_file():
        return {'ok': False, 'error': 'Tệp nguồn không tồn tại.', 'streams': []}
    try:
        st = p.stat()
        ck = f'stt_probe:{p.resolve()}|{st.st_size}|{st.st_mtime_ns}'
    except Exception:
        ck = f'stt_probe:{p}'
    if not force_refresh:
        cached = AIR.GLOBAL_CACHE.get(ck)
        if cached is not None:
            return dict(cached)
    try:
        j = json.loads(L.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(p)], timeout=15))
    except Exception as exc:
        return {'ok': False, 'error': f'Không đọc được metadata tệp: {exc}', 'streams': []}
    a_streams = [s for s in j.get('streams', []) if s.get('codec_type') == 'audio']
    v_streams = [s for s in j.get('streams', []) if s.get('codec_type') == 'video' and not (s.get('disposition') or {}).get('attached_pic')]
    dur_s = float(j.get('format', {}).get('duration') or (a_streams[0].get('duration') if a_streams else 0) or 0)
    fmt = j.get('format', {}).get('format_name', p.suffix.lstrip('.')).split(',')[0].upper()
    if not a_streams:
        res = {'ok': False, 'error': 'Video/tệp nguồn không có luồng âm thanh (No Audio Stream).', 'streams': [], 'dur_ms': round(dur_s * 1000), 'format': fmt}
        AIR.GLOBAL_CACHE.set(ck, res, ttl_s=60.0)
        return res

    def _parse_fps(val):
        try:
            if not val or val == '0/0':
                return 0.0
            if '/' in str(val):
                a, b = str(val).split('/', 1)
                return float(a) / max(1.0, float(b))
            return float(val)
        except Exception:
            return 0.0

    v0 = v_streams[0] if v_streams else {}
    v_start_ms = int(round(float(v0.get('start_time') or 0.0) * 1000.0))
    avg_fps = _parse_fps(v0.get('avg_frame_rate'))
    r_fps = _parse_fps(v0.get('r_frame_rate'))
    is_vfr = bool(avg_fps > 0 and r_fps > 0 and abs(avg_fps - r_fps) / max(1.0, r_fps) > 0.03)

    parsed = []
    for idx, s in enumerate(a_streams):
        a_start_ms = int(round(float(s.get('start_time') or 0.0) * 1000.0))
        parsed.append({
            'index': idx,
            'stream_idx': s.get('index', idx),
            'codec': s.get('codec_name', 'unknown'),
            'sample_rate': int(s.get('sample_rate') or 0),
            'channels': int(s.get('channels') or 0),
            'lang': (s.get('tags') or {}).get('language', ''),
            'start_time_ms': a_start_ms,
        })
    audio_start_ms = parsed[0]['start_time_ms']
    audio_offset_ms = audio_start_ms - v_start_ms if v_streams else 0
    res = {
        'ok': True, 'error': '', 'file': str(p.resolve()), 'name': p.name,
        'dur_ms': round(dur_s * 1000), 'format': fmt, 'streams': parsed,
        'audio_start_ms': audio_start_ms, 'video_start_ms': v_start_ms,
        'audio_offset_ms': audio_offset_ms, 'is_vfr': is_vfr,
        'avg_fps': round(avg_fps, 3), 'r_fps': round(r_fps, 3),
        'has_video': bool(v_streams),
    }
    AIR.GLOBAL_CACHE.set(ck, res, ttl_s=120.0)
    return res


def clean_stt_cues(raw_cues, enabled=True, **kwargs):
    """Non-destructive Smart Clean STT filter (backwards-compatible wrapper around SSE.smart_clean_stt_cues)."""
    cleaned, _stats = SSE.smart_clean_stt_cues(raw_cues, enabled=enabled, **kwargs)
    return cleaned


def map_source_to_timeline(src_ms, clip_tl_start, clip_src_offset, speed=1.0):
    """Exact formula (§10): timelineTime = timelineClipStart + (sourceTime - sourceIn) / speed."""
    spd = max(0.25, min(4.0, float(speed or 1.0)))
    return int(round(clip_tl_start + (src_ms - clip_src_offset) / spd))


def _overlap(a1, b1, a2, b2):
    return a1 < b2 and a2 < b1


def _find_uncovered_speech_gaps(wav_path, raw_cues, total_dur_ms, min_gap_ms=1800, rms_thresh=380.0):
    """Detect uncovered leading/trailing/internal gaps (>= min_gap_ms) that actually contain speech RMS energy
    so short/quiet/start/end cues are recovered without re-running STT on the whole video (§04D)."""
    gaps = []
    if not wav_path or not Path(wav_path).is_file() or total_dur_ms < 800:
        return gaps
    covered = sorted(
        [(max(0, int(c['start_ms'])), min(total_dur_ms, int(c['end_ms']))) for c in (raw_cues or []) if c['end_ms'] > c['start_ms']],
        key=lambda x: x[0],
    )
    merged = []
    for a, b in covered:
        if merged and a <= merged[-1][1] + 250:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    candidates = []
    cursor = 0
    for a, b in merged:
        if a - cursor >= min_gap_ms:
            candidates.append((cursor, a))
        cursor = max(cursor, b)
    if total_dur_ms - cursor >= min_gap_ms:
        candidates.append((cursor, total_dur_ms))
    if not candidates:
        return gaps
    try:
        import numpy as np
        with wave.open(str(wav_path), 'rb') as wf:
            sr = wf.getframerate() or 16000
            nch = wf.getnchannels() or 1
            sw = wf.getsampwidth()
            if sw != 2:
                return gaps
            nframes = wf.getnframes()
            for ga, gb in candidates[:12]:
                f0 = max(0, int((ga / 1000.0) * sr))
                f1 = min(nframes, int((gb / 1000.0) * sr))
                if f1 - f0 < int(sr * 0.4):
                    continue
                wf.setpos(f0)
                raw_b = wf.readframes(f1 - f0)
                if not raw_b:
                    continue
                arr = np.frombuffer(raw_b, dtype=np.int16).astype(np.float32)
                if nch > 1:
                    arr = arr.reshape(-1, nch).mean(axis=1)
                # Compute 200ms windowed peak RMS so brief quiet utterances inside a gap are caught
                win = max(1, int(sr * 0.2))
                n_w = len(arr) // win
                if n_w <= 0:
                    continue
                blocks = arr[:n_w * win].reshape(n_w, win)
                rms_vals = np.sqrt(np.mean(blocks * blocks, axis=1))
                if float(np.max(rms_vals)) >= rms_thresh:
                    gaps.append((max(0, ga - 200), min(total_dur_ms, gb + 200)))
    except Exception:
        pass
    return gaps


class STTJobRunner:
    """Executes the full 12-step Smart STT High-Precision Pipeline (reported in 8 UI stages):
      01. Đọc & kiểm tra video (PTS / audio_offset / VFR / stream probe)
      02. Trích xuất âm thanh 16kHz mono + phân tích chất lượng audio (SNR / BGM / vocal cache)
      03. Phát hiện vùng tiếng nói toàn diện (Silero VAD v5 ONNX)
      04. Nhận diện lời thoại + Word-Level Timestamps (Faster-Whisper / FunASR / Gemini + windowed chunking & checkpoints)
      05. Căn chỉnh timestamp từng từ theo biên âm thanh
      06. Phân biệt người nói (Pyannote-Seg3 + CAM++ ONNX) & Chia câu thông minh (Smart Segmentation)
      07. Rà soát vùng bỏ sót (Pass 2 no-VAD padded + optional Pass 3 Large-v3) & Smart Clean STT
      08. Kiểm tra cuối cùng & Ghi phụ đề vào Timeline (atomic Undo, Playhead & Player preserved).
    """

    LONG_VIDEO_THRESHOLD_S = 900.0   # > 15 min -> windowed chunking with overlap & checkpointing
    CHUNK_WINDOW_S = 600.0           # 10 min windows
    CHUNK_OVERLAP_S = 5.0            # 5s boundary overlap

    def __init__(self, ui, cfg, on_progress=None, on_done=None, on_error=None, on_metrics=None):
        self.ui = ui
        self.cfg = dict(cfg)
        self.on_progress = on_progress
        self.on_done = on_done
        self.on_error = on_error
        self.on_metrics = on_metrics
        self.rt = AIR.get_runtime(ui)
        self.job_id = C.uid()
        self.cancel_mgr = AIR.CancellationManager(job_id=self.job_id)
        self.cancel_ev = self.cancel_mgr.cancel_ev
        self.pause_ev = self.cancel_mgr.pause_ev
        self.state = AIR.JobState.READY
        self.running = False
        self.session_token = AIR.ResultManager.capture_session_token(ui)
        self.session_file = self.session_token.get('file', '')
        self.session_rev = self.session_token.get('revision', 0)
        self.t_start = 0.0
        self._last_emit_ts = 0.0
        self._metrics = {
            'stage_idx': 0,
            'pct': 0,
            'processed_ms': 0,
            'total_ms': int(cfg.get('src_dur_ms', 0)),
            'cue_count': 0,
            'short_count': 0,
            'speaker_count': 0,
            'review_count': 0,
            'recovered_count': 0,
            'speed_x': 0.0,
            'eta_s': 0.0,
            'elapsed_s': 0.0,
        }
        self._progress_mgr = AIR.ProgressManager(
            dispatch_ui=lambda fn: self.ui.q.put(fn),
            channel='stt',
            min_interval_s=0.125,
        )

    def cancel(self):
        self.state = AIR.JobState.CANCELLING
        self.rt.set_state('stt', self.state)
        self.cancel_mgr.cancel()

    def pause(self):
        if self.running and not self.cancel_ev.is_set():
            self.cancel_mgr.pause()
            self.state = AIR.JobState.PAUSED
            self.rt.set_state('stt', self.state)
            self._emit(4, self._metrics.get('pct', 30), 'Đang tạm dừng STT…', '⏸ Đã tạm dừng bóc phụ đề.', self._metrics.get('cue_count', 0), force=True)

    def resume(self):
        if self.running and self.pause_ev.is_set():
            self.cancel_mgr.resume()
            self.state = AIR.JobState.RUNNING
            self.rt.set_state('stt', self.state)
            self._emit(4, self._metrics.get('pct', 30), 'Đang tiếp tục bóc phụ đề…', '▶ Tiếp tục bóc phụ đề…', self._metrics.get('cue_count', 0), force=True)

    def toggle_pause(self) -> bool:
        if self.pause_ev.is_set():
            self.resume()
            return False
        self.pause()
        return True

    def _emit(self, step_idx, pct, stage, log_msg='', count=0, force=False, **extra_metrics):
        now = time.monotonic()
        if log_msg:
            AIR.GLOBAL_LOG_WRITER.write('stt', log_msg)
        elapsed = (now - self.t_start) if self.t_start else 0.0
        cap_pct = min(99, int(pct)) if self.running and step_idx < 8 else int(pct)
        self._metrics['stage_idx'] = int(step_idx)
        self._metrics['pct'] = cap_pct
        self._metrics['cue_count'] = int(count)
        self._metrics['elapsed_s'] = elapsed
        for k, v in extra_metrics.items():
            self._metrics[k] = v
        proc_ms = int(self._metrics.get('processed_ms', 0))
        tot_ms = max(1, int(self._metrics.get('total_ms', 0)))
        if elapsed > 0.25 and proc_ms > 0:
            spd_x = (proc_ms / 1000.0) / elapsed
            self._metrics['speed_x'] = round(spd_x, 2)
            rem_ms = max(0, tot_ms - proc_ms)
            self._metrics['eta_s'] = round((rem_ms / 1000.0) / max(0.05, spd_x), 1)

        self._progress_mgr.update(
            state=self.state, pct=cap_pct, stage=stage, done=count, log_msg='', force=False,
        )
        if not force and (now - self._last_emit_ts) < 0.125:
            return
        self._last_emit_ts = now
        snap = dict(self._metrics)
        if self.on_progress:
            self.ui.q.put(lambda si=step_idx, pc=cap_pct, stg=stage, lm=log_msg, cn=count, el=elapsed: self.on_progress(si, pc, stg, lm, cn, el))
        if self.on_metrics:
            self.ui.q.put(lambda m=snap: self.on_metrics(m))

    def start(self):
        self.running = True
        self.state = AIR.JobState.INITIALIZING
        self.t_start = time.monotonic()
        self._progress_mgr.reset(total=100)
        try:
            self.rt.register_job('stt', self, self.cancel_mgr, job_id=self.job_id)
        except Exception:
            pass
        threading.Thread(target=self.run_sync, name=f'tunvn_stt_{self.job_id[:6]}', daemon=True).start()

    def _prepare_segment_wav(self, src_file, stream_idx, src_in_ms, src_dur_ms, is_vfr=False):
        STT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        st = Path(src_file).stat()
        key = hashlib.sha256(f'{src_file}|{st.st_size}|{st.st_mtime_ns}|{stream_idx}|{src_in_ms}|{src_dur_ms}|{int(is_vfr)}'.encode()).hexdigest()[:16]
        wav_path = STT_CACHE_DIR / f'stt_{key}.wav'
        if wav_path.is_file() and wav_path.stat().st_size > 200:
            return wav_path, True
        tmp_wav = wav_path.with_suffix(f'.{self.job_id[:6]}.tmp.wav')
        cmd = C.base() + [
            '-ss', f'{max(0.0, src_in_ms / 1000.0):.3f}',
            '-t', f'{max(0.1, src_dur_ms / 1000.0):.3f}',
            '-i', str(src_file),
            '-map', f'0:a:{int(stream_idx)}',
            '-vn', '-ac', '1', '-ar', '16000',
        ]
        if is_vfr:
            cmd += ['-af', 'aresample=async=1:first_pts=0']
        cmd += ['-c:a', 'pcm_s16le', '-y', str(tmp_wav)]
        try:
            proc = self.rt.scheduler.run_ffmpeg(cmd, cancel_mgr=self.cancel_mgr, timeout=240.0)
            if proc.returncode != 0:
                err_txt = (proc.stderr or b'').decode('utf-8', errors='replace')[-240:]
                raise ValueError(f'FFmpeg trích xuất audio lỗi ({proc.returncode}): {err_txt}')
            if not tmp_wav.is_file() or tmp_wav.stat().st_size < 100:
                raise ValueError('Không trích xuất được âm thanh 16kHz mono để nhận diện.')
            tmp_wav.replace(wav_path)
            return wav_path, False
        finally:
            if tmp_wav.is_file():
                try:
                    tmp_wav.unlink(missing_ok=True)
                except Exception:
                    pass

    def _prepare_denoised_copy(self, wav_path):
        """Create a gentle speech-preserving filtered copy (NEVER alters original audio) for heavy BGM comparison (§10)."""
        out_p = wav_path.with_name(wav_path.stem + '_clean.wav')
        if out_p.is_file() and out_p.stat().st_size > 200:
            return out_p
        tmp_p = out_p.with_suffix(f'.{self.job_id[:6]}.tmp.wav')
        cmd = C.base() + [
            '-i', str(wav_path),
            '-af', 'highpass=f=85,lowpass=f=7600,dynaudnorm=f=150:g=11:m=6',
            '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le',
            '-y', str(tmp_p),
        ]
        try:
            proc = self.rt.scheduler.run_ffmpeg(cmd, cancel_mgr=self.cancel_mgr, timeout=180.0)
            if proc.returncode == 0 and tmp_p.is_file() and tmp_p.stat().st_size > 200:
                tmp_p.replace(out_p)
                return out_p
        except Exception:
            pass
        finally:
            if tmp_p.is_file():
                try:
                    tmp_p.unlink(missing_ok=True)
                except Exception:
                    pass
        return None

    def _load_whisper_model(self, model_path, device, speed_mode='Cân bằng'):
        """Load Faster-Whisper once via persistent ModelManager with automatic RTX/CUDA/CPU selection."""
        from faster_whisper import WhisperModel
        prof = self.rt.scheduler.recommend_stt_profile(speed_mode=speed_mode, user_device=device)
        want_cuda = prof['device'] == 'cuda' or ('CUDA' in (device or '') and self.rt.scheduler.has_ctranslate2_cuda())
        attempts = [(prof['device'], prof['compute_type'])]
        if want_cuda:
            for alt in (('cuda', 'float16'), ('cuda', 'int8_float16'), ('cpu', 'int8')):
                if alt not in attempts:
                    attempts.append(alt)
        elif ('cpu', 'int8') not in attempts:
            attempts.append(('cpu', 'int8'))

        last_err = None
        for dev, ctype in attempts:
            try:
                self.rt.scheduler.release_vram_if_pressure(keep_domain='stt')
                cache_key = ('fw', model_path, dev, ctype)
                wm = AIR.GLOBAL_MODELS.get(cache_key) or _MODEL_CACHE.get(cache_key)
                if wm is None:
                    wm = WhisperModel(
                        model_path, device=dev, compute_type=ctype,
                        cpu_threads=int(prof['cpu_threads']) if dev == 'cpu' else 4,
                        local_files_only=True,
                    )
                    AIR.GLOBAL_MODELS.put(cache_key, wm, domain='stt', vram_mb=(1800 if dev == 'cuda' else 0))
                    _MODEL_CACHE[cache_key] = wm
                return wm, dev, ctype, prof
            except Exception as exc:
                last_err = exc
                if dev == 'cuda':
                    self._emit(4, 24, '04. Chuyển chế độ ổn định…', f'⚠ CUDA ({ctype}) không khả dụng ({exc}) — thử dự phòng…', 0, force=True)
                    continue
                raise
        raise RuntimeError(f'Không nạp được Faster-Whisper: {last_err}')

    @staticmethod
    def _extract_segments_with_words(segs, offset_ms=0, cancel_mgr=None, on_seg=None):
        """Extract segment & full word-level timestamps from Faster-Whisper generator (§06)."""
        raw = []
        w_seq = 0
        for sg in segs:
            if cancel_mgr is not None and not cancel_mgr.wait_if_paused():
                break
            txt = (sg.text or '').strip()
            if not txt:
                continue
            avg_lp = getattr(sg, 'avg_logprob', None)
            conf = round(max(0.0, min(1.0, 2.71828 ** avg_lp)), 3) if avg_lp is not None else None
            no_sp = getattr(sg, 'no_speech_prob', None)
            words_out = []
            sg_words = getattr(sg, 'words', None) or []
            for w in sg_words:
                wt = str(getattr(w, 'word', '') or '')
                if not wt.strip():
                    continue
                ws = offset_ms + int(round(float(getattr(w, 'start', sg.start)) * 1000.0))
                we = offset_ms + int(round(float(getattr(w, 'end', sg.end)) * 1000.0))
                wp = getattr(w, 'probability', None)
                w_seq += 1
                words_out.append({
                    'id': f'w_{offset_ms}_{w_seq:05d}',
                    'text': wt,
                    'start_ms': max(0, ws),
                    'end_ms': max(ws + 20, we),
                    'confidence': round(float(wp), 3) if wp is not None else conf,
                    'speaker_id': '',
                })
            a_ms = words_out[0]['start_ms'] if words_out else (offset_ms + int(round(sg.start * 1000.0)))
            b_ms = words_out[-1]['end_ms'] if words_out else (offset_ms + int(round(sg.end * 1000.0)))
            item = {
                'start_ms': max(0, a_ms),
                'end_ms': max(a_ms + 40, b_ms),
                'text': txt,
                'confidence': conf,
                'no_speech_prob': round(float(no_sp), 3) if no_sp is not None else None,
                'words': words_out,
            }
            raw.append(item)
            if on_seg is not None:
                on_seg(item, len(raw))
        return raw

    def _run_faster_whisper(self, wav_path, model_path, device, lang_code, audio_dur_s, vad_params, word_ts=True):
        try:
            from faster_whisper import BatchedInferencePipeline
        except Exception:
            BatchedInferencePipeline = None

        speed_mode = self.cfg.get('speed_mode', 'Cân bằng')
        wm, dev, ctype, prof = self._load_whisper_model(model_path, device, speed_mode=speed_mode)
        lang = None if lang_code == 'auto' else lang_code
        # High-precision default beam=5 for Cân bằng & Chính xác; beam=2..3 for Nhanh (§04)
        beam_size = 5 if speed_mode in ('Chính xác', 'Cân bằng') else max(2, int(prof['beam_size']))
        batch_size = int(prof['batch_size'])

        def _transcribe_file(audio_file, use_batch=True, vad_on=True, v_params=None, offset_ms=0, base_pct=28, span_pct=36):
            cur_bs = batch_size
            base_kw = dict(
                language=lang,
                task='transcribe',
                beam_size=beam_size,
                temperature=0.0,
                word_timestamps=bool(word_ts),
                vad_filter=bool(vad_on),
                condition_on_previous_text=False,
                no_speech_threshold=0.6,
                log_prob_threshold=-1.0,
                compression_ratio_threshold=2.4,
            )
            if v_params and vad_on:
                base_kw['vad_parameters'] = v_params

            segs, info = None, None
            if use_batch and BatchedInferencePipeline is not None and cur_bs >= 2 and audio_dur_s >= 20.0:
                bp_key = ('fw_batched', model_path, dev, ctype)
                bp = AIR.GLOBAL_MODELS.get(bp_key)
                if bp is None:
                    bp = BatchedInferencePipeline(model=wm)
                    AIR.GLOBAL_MODELS.put(bp_key, bp, domain='stt', vram_mb=0)
                while cur_bs >= 2:
                    try:
                        bkw = dict(base_kw, batch_size=cur_bs)
                        segs, info = bp.transcribe(str(audio_file), **bkw)
                        break
                    except RuntimeError as oom_exc:
                        if 'out of memory' in str(oom_exc).lower() and cur_bs > 2:
                            cur_bs = max(2, cur_bs // 2)
                            self._emit(4, base_pct, f'04. Giảm batch={cur_bs} tối ưu VRAM…', f'⚠ Giảm batch xuống {cur_bs} tránh tràn VRAM.', 0, force=True)
                            continue
                        raise
            if segs is None:
                try:
                    segs, info = wm.transcribe(str(audio_file), **base_kw)
                except Exception as vad_exc:
                    low_msg = str(vad_exc).lower()
                    if any(k in low_msg for k in ('onnx', 'silero', 'vad', 'batched')):
                        self._emit(4, base_pct, '04. Nhận diện (dự phòng không VAD nội bộ)…', f'VAD nội bộ dự phòng ({vad_exc}); tiếp tục trực tiếp.', 0, force=True)
                        fb_kw = dict(base_kw, vad_filter=False)
                        fb_kw.pop('vad_parameters', None)
                        segs, info = wm.transcribe(str(audio_file), **fb_kw)
                    else:
                        raise

            det_l = getattr(info, 'language', lang or 'auto')
            def _on_seg(item, cnt):
                pct = base_pct + int(span_pct * min(1.0, (item['end_ms'] / max(200.0, audio_dur_s * 1000.0))))
                short_n = 1 if (item['end_ms'] - item['start_ms']) < 1000 else 0
                self._emit(
                    4, pct, f'04. Nhận diện lời thoại ({dev.upper()} · {speed_mode})…',
                    f'  [{E.stamp(item["start_ms"])}] {item["text"][:54]}',
                    cnt, processed_ms=item['end_ms'],
                )

            cues = self._extract_segments_with_words(segs, offset_ms=offset_ms, cancel_mgr=self.cancel_mgr, on_seg=_on_seg)
            return cues, det_l

        # Long video (> 15 min): overlapping windows + per-chunk JSON checkpoint (§12)
        if audio_dur_s > self.LONG_VIDEO_THRESHOLD_S:
            ckpt_dir = STT_CACHE_DIR / 'checkpoints'
            ckpt_dir.mkdir(parents=True, exist_ok=True)
            ckpt_key = hashlib.sha256(f'{wav_path}|{model_path}|{lang_code}|{speed_mode}'.encode()).hexdigest()[:14]
            ckpt_file = ckpt_dir / f'ckpt_{ckpt_key}.json'
            done_chunks = {}
            if ckpt_file.is_file():
                try:
                    done_chunks = json.loads(ckpt_file.read_text(encoding='utf8'))
                except Exception:
                    done_chunks = {}

            all_cues = []
            det_lang = lang or 'auto'
            win_ms = int(self.CHUNK_WINDOW_S * 1000)
            ov_ms = int(self.CHUNK_OVERLAP_S * 1000)
            tot_ms = int(round(audio_dur_s * 1000.0))
            starts = list(range(0, tot_ms, max(1000, win_ms - ov_ms)))
            with tempfile.TemporaryDirectory(prefix='tunvn_stt_win_') as wdir:
                for ci, ca in enumerate(starts):
                    if not self.cancel_mgr.wait_if_paused():
                        break
                    cb = min(tot_ms, ca + win_ms)
                    ck = str(ci)
                    if ck in done_chunks:
                        chunk_cues = done_chunks[ck].get('cues', [])
                        det_lang = done_chunks[ck].get('lang', det_lang)
                        all_cues.extend(chunk_cues)
                        self._emit(4, 28 + int(36 * (ci + 1) / len(starts)), f'04. Khôi phục checkpoint đoạn {ci + 1}/{len(starts)}…', f'↺ Dùng checkpoint đoạn {ci + 1}/{len(starts)} ({len(chunk_cues)} câu).', len(all_cues), processed_ms=cb, force=True)
                        continue
                    slice_p = Path(wdir) / f'win_{ci}.wav'
                    if not SSE.write_wav_slice(wav_path, slice_p, ca, cb):
                        continue
                    chunk_cues, dl = _transcribe_file(
                        slice_p, use_batch=True, vad_on=True, v_params=vad_params,
                        offset_ms=ca, base_pct=28 + int(36 * ci / len(starts)), span_pct=max(1, int(36 / len(starts))),
                    )
                    if dl and dl != 'auto':
                        det_lang = dl
                    all_cues.extend(chunk_cues)
                    done_chunks[ck] = {'lang': det_lang, 'cues': chunk_cues}
                    try:
                        ckpt_file.write_text(json.dumps(done_chunks, ensure_ascii=False), encoding='utf8')
                    except Exception:
                        pass
            if not self.cancel_ev.is_set() and ckpt_file.is_file():
                try:
                    ckpt_file.unlink(missing_ok=True)
                except Exception:
                    pass
            return all_cues, det_lang, wm, dev, ctype

        # Standard single-pass with full word timestamps
        raw, det_lang = _transcribe_file(wav_path, use_batch=True, vad_on=True, v_params=vad_params, offset_ms=0)
        return raw, det_lang, wm, dev, ctype

    def _run_missing_speech_recovery(
        self,
        wav_path,
        alt_wav_path,
        wm,
        cues,
        vad_regions,
        total_dur_ms,
        lang_code,
        device,
        current_model_name,
        enable_pass3=True,
        word_ts=True,
        frame_probs=None,
        frame_ms=32.0,
        source_file='',
        ocr_crosscheck=False,
        extra_ocr_targets=None,
    ):
        """Pass 2 (windowed 1.5s-padded no-VAD re-scan on abnormal 1-char/long cues, uncovered VAD regions,
        OCR-only missing-ASR regions & low-conf cues) & optional Pass 3 (Large-v3 high-accuracy fallback) (§05, §09, §10)."""
        targets = SSE.find_missing_speech_regions(
            vad_regions, cues, total_dur_ms,
            min_uncovered_ms=110, low_conf_thresh=0.45,
            frame_probs=frame_probs, frame_ms=frame_ms,
        )
        # Add OCR-only regions where on-screen subtitle existed but ASR missed it (§05, §07)
        for ot in (extra_ocr_targets or []):
            oa, ob = int(ot.get('start_ms', 0)), int(ot.get('end_ms', 0))
            if ob > oa:
                targets.append({
                    'start_ms': max(0, oa - 1500),
                    'end_ms': min(total_dur_ms, ob + 1500),
                    'raw_a': oa, 'raw_b': ob,
                    'kind': 'ocr_missing_asr',
                    'ocr_text': ot.get('ocr_text', ''),
                    'vad_max_prob': 0.65,
                    'windows': SSE.split_recovery_windows(oa, ob, total_dur_ms, pad_ms=1500),
                })
        if not targets or wm is None:
            return cues, {'targets': 0, 'recovered': 0, 'pass3_used': 0, 'unresolved': 0, 'abnormal_fixed': 0, 'uncovered_list': []}

        # Cap automatic retries so long noisy videos never stall (§10)
        targets = targets[:24]
        lang = None if (not lang_code or lang_code == 'auto') else lang_code
        recovered = 0
        abnormal_fixed = 0
        unresolved_targets = []
        replaced_indices = set()
        extra_cues = []
        abn_cnt = sum(1 for t in targets if t['kind'] == 'abnormal_cue')
        self._emit(
            7, 78,
            f'07. Rà soát {len(targets)} vùng nghi sót / bất thường…',
            f'Pass 2: {len(targets)} vùng (bất thường: {abn_cnt}, thiếu/tin cậy thấp: {len(targets) - abn_cnt})…',
            len(cues), force=True,
        )

        def _transcribe_slice(model_obj, slice_file, ga_ms):
            try:
                g_segs, _ = model_obj.transcribe(
                    str(slice_file),
                    language=lang,
                    task='transcribe',
                    beam_size=5,
                    temperature=0.0,
                    word_timestamps=bool(word_ts),
                    vad_filter=False,
                    condition_on_previous_text=False,
                    no_speech_threshold=0.72,
                    log_prob_threshold=-1.2,
                )
                return self._extract_segments_with_words(g_segs, offset_ms=ga_ms, cancel_mgr=self.cancel_mgr)
            except Exception:
                return []

        def _transcribe_windowed(model_obj, audio_src, target_dict, gdir, tag):
            # 1.5s context padding around suspicious regions so short words are decoded in context (§05)
            wins = target_dict.get('windows') or SSE.split_recovery_windows(target_dict['raw_a'], target_dict['raw_b'], total_dur_ms, pad_ms=1500)
            collected = []
            for wi, w in enumerate(wins):
                if not self.cancel_mgr.wait_if_paused():
                    break
                dec_a, dec_b = int(w['decode_start_ms']), int(w['decode_end_ms'])
                abs_a, abs_b = int(w['absolute_start_ms']), int(w['absolute_end_ms'])
                sl_p = Path(gdir) / f'{tag}_w{wi}.wav'
                if not SSE.write_wav_slice(audio_src, sl_p, dec_a, dec_b):
                    continue
                seg_list = _transcribe_slice(model_obj, sl_p, dec_a)
                # Keep only segments whose midpoint falls inside this window's owned [abs_a, abs_b] range (§11)
                for seg in seg_list:
                    mid = 0.5 * (seg['start_ms'] + seg['end_ms'])
                    if (abs_a - 120) <= mid <= (abs_b + 120):
                        if not any(_overlap(seg['start_ms'], seg['end_ms'], ex['start_ms'], ex['end_ms']) and seg['text'].strip() == ex['text'].strip() for ex in collected):
                            collected.append(seg)
            return collected

        with tempfile.TemporaryDirectory(prefix='tunvn_stt_rec_') as gdir:
            for idx, t in enumerate(targets):
                if not self.cancel_mgr.wait_if_paused():
                    break
                cand = _transcribe_windowed(wm, wav_path, t, gdir, f'p2o_{idx}')

                # If heavy BGM copy exists, compare and take cleaner/higher-confidence result (§10)
                if alt_wav_path is not None and Path(alt_wav_path).is_file():
                    cand_alt = _transcribe_windowed(wm, alt_wav_path, t, gdir, f'p2a_{idx}')
                    avg_o = sum((x.get('confidence') or 0.0) for x in cand) / max(1, len(cand))
                    avg_a = sum((x.get('confidence') or 0.0) for x in cand_alt) / max(1, len(cand_alt))
                    if cand_alt and (not cand or avg_a > avg_o + 0.06):
                        cand = cand_alt

                if t['kind'] == 'abnormal_cue' and 'cue_index' in t:
                    ci = t['cue_index']
                    healthy_cand = [g for g in cand if not (SSE.SubtitleQualityValidator.check_cue(g) or {}).get('severe')]
                    if healthy_cand and ci < len(cues):
                        replaced_indices.add(ci)
                        for g in healthy_cand:
                            g['recovered'] = True
                            extra_cues.append(g)
                        recovered += len(healthy_cand)
                        abnormal_fixed += 1
                    else:
                        if ocr_crosscheck and source_file:
                            ocr_info = SSE.probe_hardsub_changes_in_region(source_file, t['raw_a'], t['raw_b'])
                            if ocr_info.get('multi_subtitle_detected'):
                                t['reason'] = f"{t.get('reason', '')}; OCR phát hiện {ocr_info['changes']} lần đổi phụ đề gốc"
                        unresolved_targets.append(t)
                elif t['kind'] == 'low_confidence' and 'cue_index' in t:
                    ci = t['cue_index']
                    if cand and ci < len(cues):
                        best = max(cand, key=lambda x: x.get('confidence') or 0.0)
                        if (best.get('confidence') or 0.0) > (t.get('orig_conf') or 0.0) + 0.05:
                            best['recovered'] = True
                            cues[ci] = best
                            recovered += 1
                            continue
                    unresolved_targets.append(t)
                else:
                    added_here = 0
                    for g in cand:
                        if not any(_overlap(g['start_ms'], g['end_ms'], r['start_ms'], r['end_ms']) for ri, r in enumerate(cues) if ri not in replaced_indices):
                            g['recovered'] = True
                            extra_cues.append(g)
                            recovered += 1
                            added_here += 1
                    if added_here == 0 and t.get('vad_max_prob', 0.0) >= 0.50:
                        unresolved_targets.append(t)

            # PASS 3: Optional high-accuracy Large-v3 ONLY when GPU CUDA & sufficient VRAM allow (§09, §12)
            pass3_used = 0
            still_unresolved = []
            hw_snap = self.rt.scheduler.hardware_snapshot()
            want_cpu_only = ('CPU' in (device or '') and 'CUDA' not in (device or '') and 'Auto' not in (device or ''))
            can_pass3_gpu = (not want_cpu_only) and hw_snap.get('ct2_cuda', False) and (hw_snap.get('vram_free_mb', 0) >= 2400 or hw_snap.get('vram_total_mb', 0) == 0)
            if enable_pass3 and can_pass3_gpu and unresolved_targets and not self.cancel_ev.is_set():
                fb_mod = SSE.pick_high_accuracy_fallback_model(current_model_name)
                if fb_mod is not None:
                    try:
                        self._emit(7, 84, f"07. Rà soát chính xác cao ({fb_mod['name']}) trên {min(8, len(unresolved_targets))} vùng…",
                                   f"Pass 3 ({fb_mod['name']}) chỉ quét {min(8, len(unresolved_targets))} đoạn chưa đạt yêu cầu…", len(cues), force=True)
                        wm3, _, _, _ = self._load_whisper_model(fb_mod['path'], device, speed_mode='Chính xác')
                        for idx, t in enumerate(unresolved_targets[:8]):
                            if not self.cancel_mgr.wait_if_paused():
                                break
                            cand3 = _transcribe_windowed(wm3, alt_wav_path or wav_path, t, gdir, f'p3_{idx}')
                            pass3_used += 1
                            if t['kind'] == 'abnormal_cue' and 'cue_index' in t:
                                ci = t['cue_index']
                                healthy3 = [g for g in cand3 if not (SSE.SubtitleQualityValidator.check_cue(g) or {}).get('severe')]
                                if healthy3 and ci < len(cues):
                                    replaced_indices.add(ci)
                                    for g in healthy3:
                                        g['recovered'] = True
                                        extra_cues.append(g)
                                    recovered += len(healthy3)
                                    abnormal_fixed += 1
                                    continue
                                still_unresolved.append(t)
                            elif t['kind'] == 'low_confidence' and 'cue_index' in t:
                                ci = t['cue_index']
                                if cand3 and ci < len(cues):
                                    best = max(cand3, key=lambda x: x.get('confidence') or 0.0)
                                    if (best.get('confidence') or 0.0) > (cues[ci].get('confidence') or 0.0) + 0.04:
                                        best['recovered'] = True
                                        cues[ci] = best
                                        recovered += 1
                                        continue
                                still_unresolved.append(t)
                            else:
                                added3 = 0
                                for g in cand3:
                                    if not any(_overlap(g['start_ms'], g['end_ms'], r['start_ms'], r['end_ms']) for ri, r in enumerate(cues) if ri not in replaced_indices):
                                        g['recovered'] = True
                                        extra_cues.append(g)
                                        recovered += 1
                                        added3 += 1
                                if added3 == 0:
                                    still_unresolved.append(t)
                        still_unresolved.extend(unresolved_targets[8:])
                    except Exception:
                        still_unresolved = unresolved_targets
                else:
                    still_unresolved = unresolved_targets
            else:
                still_unresolved = unresolved_targets

        # Apply replacements atomically: drop replaced degenerate cues, merge newly recovered cues
        if replaced_indices or extra_cues:
            cues = [c for i, c in enumerate(cues) if i not in replaced_indices] + extra_cues

        # Flag still-unresolved abnormal cues clearly as 'review' (NEVER hide abnormal 1-char 25s cues!)
        for t in still_unresolved:
            if t['kind'] == 'abnormal_cue':
                for c in cues:
                    if int(c.get('start_ms', -1)) == int(t['raw_a']) and int(c.get('end_ms', -1)) == int(t['raw_b']):
                        c['status'] = 'review'
                        c['reason'] = t.get('reason') or 'Phụ đề bất thường — cần quét lại hoặc kiểm tra'

        # Keep genuinely unresolved strong-VAD speech regions as review markers (NEVER hallucinate text!)
        unresolved_marked = 0
        uncovered_list = []
        for t in still_unresolved:
            if t['kind'] == 'uncovered_speech' and t.get('vad_max_prob', 0.0) >= 0.55 and (t['raw_b'] - t['raw_a']) >= 280:
                uncovered_list.append({'start_ms': int(t['raw_a']), 'end_ms': int(t['raw_b']), 'vad_max_prob': float(t.get('vad_max_prob', 0.0))})
                if not any(_overlap(t['raw_a'], t['raw_b'], r['start_ms'], r['end_ms']) for r in cues):
                    cues.append({
                        'start_ms': int(t['raw_a']),
                        'end_ms': int(t['raw_b']),
                        'text': '',
                        'confidence': 0.0,
                        'words': [],
                        'unresolved_speech_gap': True,
                        'status': 'review',
                        'reason': 'Vùng có tiếng nói nhưng chưa nhận diện rõ — cần nghe & nhập thủ công',
                    })
                    unresolved_marked += 1

        cues.sort(key=lambda x: x['start_ms'])
        if recovered > 0:
            self._emit(7, 88, f'07. Đã khôi phục thêm {recovered} đoạn thoại', f'✓ Khôi phục {recovered} đoạn thoại (sửa bất thường: {abnormal_fixed}).', len(cues), recovered_count=recovered, force=True)
        return cues, {
            'targets': len(targets),
            'recovered': recovered,
            'abnormal_fixed': abnormal_fixed,
            'pass3_used': pass3_used,
            'unresolved': unresolved_marked,
            'uncovered_list': uncovered_list,
        }

    def _run_qwen3_asr(self, wav_path, model_path, device, lang_code):
        """Real Qwen3-ASR local backend — NEVER fakes ASR with Ollama text LLM (§02)."""
        import importlib.util as _ilu
        if _ilu.find_spec('qwen_asr') is None:
            raise ValueError(
                'Chưa cài đặt gói `qwen-asr` cho Qwen3-ASR. '
                'Vào Trung tâm hệ thống → Tài nguyên AI → Bóc tách phụ đề thông minh để tải model & runtime chính thức, '
                'hoặc chuyển sang Faster-Whisper (Local) đang sẵn sàng.'
            )
        mp = Path(model_path or '')
        if not mp.is_dir() or not any(mp.glob('*.safetensors')):
            raise ValueError(
                f'Chưa có trọng số Qwen3-ASR tại {mp}. '
                'Hãy nhấn "⬇ Tải model" để tải từ Hugging Face (Qwen/Qwen3-ASR-1.7B hoặc 0.6B).'
            )
        from qwen_asr import Qwen3ASRModel
        import torch
        dev = 'cuda:0' if ('CPU' not in (device or '') and torch.cuda.is_available()) else 'cpu'
        dtype = torch.bfloat16 if 'cuda' in dev else torch.float32
        cache_key = ('qwen3_asr', str(mp), dev)
        qm = AIR.GLOBAL_MODELS.get(cache_key) or _MODEL_CACHE.get(cache_key)
        if qm is None:
            qm = Qwen3ASRModel.from_pretrained(str(mp), dtype=dtype, device_map=dev)
            AIR.GLOBAL_MODELS.put(cache_key, qm, domain='stt', vram_mb=(3600 if 'cuda' in dev else 0))
            _MODEL_CACHE[cache_key] = qm
        lang_map = {'zh': 'Chinese', 'vi': 'Vietnamese', 'en': 'English', 'ja': 'Japanese', 'ko': 'Korean'}
        lang_arg = lang_map.get(lang_code) if lang_code and lang_code != 'auto' else None
        results = qm.transcribe(audio=str(wav_path), language=lang_arg)
        raw = []
        det_lang = lang_code if lang_code != 'auto' else 'auto'
        for r in (results if isinstance(results, list) else [results]):
            txt = (getattr(r, 'text', '') or (r.get('text', '') if isinstance(r, dict) else '')).strip()
            if not txt:
                continue
            dl = getattr(r, 'language', '') or (r.get('language', '') if isinstance(r, dict) else '')
            if dl:
                det_lang = dl
            raw.append({
                'start_ms': 0,
                'end_ms': int(self.cfg.get('src_dur_ms', 2000)),
                'text': txt,
                'confidence': 0.90,
                'words': [],
                'source_kind': 'stt',
            })
        return raw, det_lang

    def _run_funasr(self, wav_path, model_path, device, lang_code):
        from funasr import AutoModel
        dev = 'cuda:0' if 'CUDA' in device else 'cpu'
        cache_key = ('funasr', model_path, dev)
        am = AIR.GLOBAL_MODELS.get(cache_key) or _MODEL_CACHE.get(cache_key)
        if am is None:
            try:
                am = AutoModel(model=model_path, device=dev, disable_update=True)
            except Exception:
                am = AutoModel(model=model_path, device='cpu', disable_update=True)
            AIR.GLOBAL_MODELS.put(cache_key, am, domain='stt', vram_mb=(1400 if 'cuda' in dev else 0))
            _MODEL_CACHE[cache_key] = am
        res = am.generate(input=str(wav_path), language=lang_code if lang_code != 'auto' else 'auto')
        raw = []
        for item in (res if isinstance(res, list) else []):
            if not self.cancel_mgr.wait_if_paused():
                break
            txt = (item.get('text') or '').strip()
            if not txt:
                continue
            ts = item.get('timestamp')
            if isinstance(ts, list) and ts and isinstance(ts[0], (list, tuple)):
                a_ms, b_ms = int(ts[0][0]), int(ts[-1][1])
            else:
                a_ms, b_ms = 0, int(self.cfg.get('seg_src_dur_ms', 2000))
            raw.append({'start_ms': a_ms, 'end_ms': max(a_ms + 100, b_ms), 'text': txt, 'confidence': None, 'words': []})
        return raw, (lang_code if lang_code != 'auto' else 'zh')

    def run_sync(self):
        try:
            if not self.t_start:
                self.t_start = time.monotonic()
            cfg = self.cfg
            src_file = cfg['source_file']
            self.state = AIR.JobState.RUNNING
            self.rt.set_state('stt', self.state)

            # ── STAGE 01: Đọc & kiểm tra video + Tự động xác định nguồn phụ đề (§05) ──
            source_mode = cfg.get('source_mode', SOURCE_MODES[0])
            video_id = SSE.compute_video_id(src_file)
            self._emit(1, 4, '01. Đọc & kiểm tra nguồn Video/Audio…', f'Kiểm tra nguồn: {Path(src_file).name} ({source_mode})', force=True)

            # Check embedded subtitle track first when Tự động thông minh or Đọc Track phụ đề có sẵn (§05)
            if source_mode in (SOURCE_MODES[0], SOURCE_MODES[4]):
                emb = SSE.probe_embedded_subtitles(src_file)
                if emb.get('has_text'):
                    self._emit(1, 20, '01. Phát hiện Track phụ đề nhúng — trích xuất trực tiếp…',
                               f'✓ Tìm thấy {len(emb["text_streams"])} track phụ đề văn bản nhúng trong video.', force=True)
                    emb_cues = SSE.extract_embedded_subtitles(src_file, sub_idx=0)
                    if emb_cues:
                        clip_tl_a, clip_tl_b = int(cfg['tl_start_ms']), int(cfg['tl_end_ms'])
                        src_in_ms = int(cfg['src_in_ms'])
                        spd = max(0.25, min(4.0, float(cfg.get('speed', 1.0))))
                        aligned = []
                        for item in emb_cues:
                            if item['end_ms'] <= src_in_ms or item['start_ms'] >= src_in_ms + int(cfg['src_dur_ms']):
                                continue
                            tl_a = max(clip_tl_a, map_source_to_timeline(item['start_ms'], clip_tl_a, src_in_ms, spd))
                            tl_b = min(clip_tl_b, map_source_to_timeline(item['end_ms'], clip_tl_a, src_in_ms, spd))
                            if tl_b <= tl_a:
                                continue
                            aligned.append({
                                'tl_a': tl_a, 'tl_b': tl_b,
                                'src_a': int(item['start_ms']), 'src_b': int(item['end_ms']),
                                'text': item['text'], 'raw_text': item['text'],
                                'confidence': 1.0, 'status': 'ok', 'reason': '',
                                'speaker_id': 'SPEAKER_01', 'speaker_conf': None, 'words': [],
                                'is_short': (tl_b - tl_a) < 1000, 'recovered': False, 'overlap': False,
                                'source_kind': 'embedded_sub',
                            })
                        elapsed = time.monotonic() - self.t_start
                        usum = SSE.build_unified_stt_summary(
                            aligned, vad_regions=[], uncovered_list=[], recovered_count=0,
                            elapsed_s=elapsed, model_name='Track phụ đề nhúng (FFmpeg)', requested_model=cfg['model_name'],
                        )
                        payload = {
                            'aligned': aligned, 'detected_lang': emb['text_streams'][0].get('lang') or cfg['lang_code'],
                            'elapsed': elapsed, 'source_name': Path(src_file).name,
                            'model_name': 'Track phụ đề nhúng (FFmpeg)', 'requested_model': cfg['model_name'],
                            'source_mode': source_mode, 'target_track': cfg['target_track'],
                            'tl_a': clip_tl_a, 'tl_b': clip_tl_b, 'source_clip_id': cfg.get('source_clip_id', ''),
                            'conflict_mode': cfg.get('conflict_mode', CONFLICT_MODES[0]),
                            'protect_manual': bool(cfg.get('protect_manual', True)),
                            'auto_update_timeline': bool(cfg.get('auto_update_timeline', True)),
                            'total_dur_ms': int(cfg['src_dur_ms']),
                            'short_under_1s': usum['short_under_1s'], 'short_under_05s': usum['short_under_05s'],
                            'vad_regions_count': 0, 'uncovered_regions': 0, 'uncovered_vad_list': [],
                            'recovered_count': 0, 'duplicates_removed': 0, 'speaker_count': 0, 'overlap_count': 0,
                            'audio_quality': {}, 'wav_path': '', 'unified_summary': usum,
                        }
                        self.ui.q.put(lambda p=payload: self._dispatch_commit(p))
                        return
                elif source_mode == SOURCE_MODES[4]:
                    raise ValueError('Video này không có Track phụ đề dạng văn bản nhúng sẵn. Hãy chọn "Tự động thông minh" hoặc "Nhận diện giọng nói (STT)".')

            # Hardsub OCR-only mode (§05, §09)
            if source_mode == SOURCE_MODES[2]:
                self._emit(2, 20, '02. Quét phụ đề cứng trên khung hình (RapidOCR)…',
                           'Đang quét vùng phụ đề dưới khung hình (loại watermark phía trên)…', force=True)
                ocr_cues = SSE.extract_hardsub_ocr_cues(
                    src_file, start_ms=int(cfg['src_in_ms']),
                    end_ms=int(cfg['src_in_ms']) + int(cfg['src_dur_ms']),
                    sample_fps=4.0, cancel_ev=self.cancel_ev,
                )
                clip_tl_a, clip_tl_b = int(cfg['tl_start_ms']), int(cfg['tl_end_ms'])
                src_in_ms = int(cfg['src_in_ms'])
                spd = max(0.25, min(4.0, float(cfg.get('speed', 1.0))))
                aligned = []
                for item in (ocr_cues or []):
                    tl_a = max(clip_tl_a, map_source_to_timeline(item['start_ms'], clip_tl_a, src_in_ms, spd))
                    tl_b = min(clip_tl_b, map_source_to_timeline(item['end_ms'], clip_tl_a, src_in_ms, spd))
                    if tl_b <= tl_a:
                        continue
                    aligned.append({
                        'tl_a': tl_a, 'tl_b': tl_b,
                        'src_a': int(item['start_ms']), 'src_b': int(item['end_ms']),
                        'text': item['text'], 'raw_text': item['text'],
                        'confidence': item.get('confidence', 0.85), 'status': 'ok', 'reason': '',
                        'speaker_id': 'SPEAKER_01', 'speaker_conf': None, 'words': [],
                        'is_short': (tl_b - tl_a) < 1000, 'recovered': False, 'overlap': False,
                        'source_kind': 'ocr',
                    })
                elapsed = time.monotonic() - self.t_start
                usum = SSE.build_unified_stt_summary(
                    aligned, vad_regions=[], uncovered_list=[], recovered_count=0,
                    elapsed_s=elapsed, model_name='RapidOCR (Hardsub)', requested_model=cfg['model_name'],
                )
                payload = {
                    'aligned': aligned, 'detected_lang': cfg['lang_code'], 'elapsed': elapsed,
                    'source_name': Path(src_file).name, 'model_name': 'RapidOCR (Hardsub)',
                    'requested_model': cfg['model_name'], 'source_mode': source_mode,
                    'target_track': cfg['target_track'], 'tl_a': clip_tl_a, 'tl_b': clip_tl_b,
                    'source_clip_id': cfg.get('source_clip_id', ''),
                    'conflict_mode': cfg.get('conflict_mode', CONFLICT_MODES[0]),
                    'protect_manual': bool(cfg.get('protect_manual', True)),
                    'auto_update_timeline': bool(cfg.get('auto_update_timeline', True)),
                    'total_dur_ms': int(cfg['src_dur_ms']),
                    'short_under_1s': usum['short_under_1s'], 'short_under_05s': usum['short_under_05s'],
                    'vad_regions_count': 0, 'uncovered_regions': 0, 'uncovered_vad_list': [],
                    'recovered_count': 0, 'duplicates_removed': 0, 'speaker_count': 0, 'overlap_count': 0,
                    'audio_quality': {}, 'wav_path': '', 'unified_summary': usum,
                }
                self.ui.q.put(lambda p=payload: self._dispatch_commit(p))
                return

            meta = probe_audio_metadata(src_file)
            if not meta['ok']:
                raise ValueError(meta['error'])
            audio_offset_ms = int(meta.get('audio_offset_ms', 0))
            is_vfr = bool(meta.get('is_vfr', False))
            if is_vfr or abs(audio_offset_ms) >= 20:
                self._emit(1, 6, '01. Đã phát hiện thông số đồng bộ audio…',
                           f'  PTS/Sync: audio_offset={audio_offset_ms}ms • VFR={is_vfr} • FPS={meta.get("avg_fps", 0)}', force=True)
            if not self.cancel_mgr.wait_if_paused():
                return self._finish_cancelled()

            # ── STAGE 02: Trích xuất âm thanh & Phân tích chất lượng audio ──
            self._emit(2, 10, '02. Trích xuất âm thanh 16kHz & phân tích chất lượng…',
                       f"Chuẩn hóa âm thanh [{E.stamp(cfg['src_in_ms'])} → {E.stamp(cfg['src_in_ms'] + cfg['src_dur_ms'])}]", force=True)
            wav_path, from_cache = self._prepare_segment_wav(
                src_file, cfg.get('stream_idx', 0), cfg['src_in_ms'], cfg['src_dur_ms'], is_vfr=is_vfr
            )
            audio_f32, sr = SSE.read_wav_mono_f32(wav_path)
            total_wav_ms = int(round((len(audio_f32) / float(max(1, sr))) * 1000.0))
            audio_q = SSE.analyze_audio_quality(audio_f32, sr=sr)
            alt_wav_path = None
            if cfg.get('audio_optimize', True) and audio_q.get('heavy_bgm_or_noise'):
                cached_voc = SSE.find_cached_vocal_stem(src_file)
                if cached_voc is not None and cfg['src_in_ms'] == 0:
                    alt_wav_path = cached_voc
                    self._emit(2, 15, '02. Tái sử dụng vocal stem từ Cache…', '✓ Phát hiện nhạc nền lớn — dùng lại vocal stem cache để đối chiếu đoạn khó.', force=True)
                else:
                    alt_wav_path = self._prepare_denoised_copy(wav_path)
                    if alt_wav_path is not None:
                        self._emit(2, 15, '02. Tạo bản sao lọc nhiễu nhẹ…', f'✓ Audio SNR={audio_q["snr_db"]}dB — tạo bản sao lọc nhẹ (giữ nguyên file gốc).', force=True)
            else:
                self._emit(2, 15, '02. Chuẩn bị âm thanh hoàn tất',
                           f'{"Cache WAV" if from_cache else "WAV 16kHz"} • SNR={audio_q["snr_db"]}dB • RMS={audio_q["rms_dbfs"]}dBFS', force=True)
            if not self.cancel_mgr.wait_if_paused():
                return self._finish_cancelled()

            # ── STAGE 03: Phát hiện vùng tiếng nói (Silero VAD ONNX) ──
            vad_thresh = float(cfg.get('vad_threshold', audio_q.get('recommended_vad_threshold', 0.35)))
            min_speech_ms = int(cfg.get('min_speech_ms', 80))
            min_silence_ms = int(cfg.get('min_silence_ms', 180))
            speech_pad_ms = int(cfg.get('speech_pad_ms', 150))
            self._emit(3, 18, '03. Phát hiện toàn bộ vùng có tiếng nói (Silero VAD)…',
                       f'Silero VAD: threshold={vad_thresh:.2f}, min_speech={min_speech_ms}ms, min_silence={min_silence_ms}ms, pad={speech_pad_ms}ms', force=True)
            vad_detector = SSE.SileroVADOnnx()
            vad_regions, frame_probs, frame_ms = vad_detector.detect_speech_regions(
                audio_f32, sr=sr,
                threshold=vad_thresh,
                min_speech_duration_ms=min_speech_ms,
                min_silence_duration_ms=min_silence_ms,
                speech_pad_ms=speech_pad_ms,
                cancel_ev=self.cancel_ev,
            )
            self._emit(3, 24, f'03. Phát hiện {len(vad_regions)} vùng có tiếng nói',
                       f'✓ Silero VAD phát hiện {len(vad_regions)} vùng thoại.', force=True)
            if not self.cancel_mgr.wait_if_paused():
                return self._finish_cancelled()

            # ── STAGE 04: Nhận diện lời thoại & Word Timestamps ──
            self._emit(4, 26, f"04. Nhận diện lời thoại ({cfg['model_name']})…", f"Bắt đầu chạy {cfg['engine']} • {cfg['model_name']}", force=True)
            vad_fw_params = {
                'threshold': vad_thresh,
                'min_speech_duration_ms': min_speech_ms,
                'min_silence_duration_ms': min_silence_ms,
                'speech_pad_ms': speech_pad_ms,
            }
            wm_loaded = None
            actual_device = cfg.get('device', 'Auto')
            word_ts_on = bool(cfg.get('word_timestamps', True))
            if cfg['engine'] == 'Faster-Whisper (Local)':
                raw_cues, det_lang, wm_loaded, _dev, _ct = self._run_faster_whisper(
                    wav_path, cfg['model_path'], cfg['device'], cfg['lang_code'],
                    total_wav_ms / 1000.0, vad_params=vad_fw_params, word_ts=word_ts_on,
                )
                actual_device = f'{_dev.upper()} ({_ct})'
            elif cfg['engine'] == 'Qwen3-ASR (Local)':
                raw_cues, det_lang = self._run_qwen3_asr(wav_path, cfg['model_path'], cfg['device'], cfg['lang_code'])
                actual_device = 'GPU/CPU (Qwen3-ASR)'
            elif cfg['engine'] == 'FunASR / SenseVoice (Local)':
                raw_cues, det_lang = self._run_funasr(wav_path, cfg['model_path'], cfg['device'], cfg['lang_code'])
                actual_device = cfg.get('device', 'CPU')
            elif cfg['engine'] == 'Google Gemini Transcribe (Cloud)':
                g_cues = self.ui.gemini.transcribe(wav_path, model_id=cfg['model_name'], lang=cfg['lang_code'], verbatim=True)
                raw_cues = [
                    {'start_ms': int(x.get('start_ms', 0)), 'end_ms': int(x.get('end_ms', 0)),
                     'text': x.get('text', ''), 'confidence': x.get('confidence'), 'words': []}
                    for x in g_cues if int(x.get('end_ms', 0)) > int(x.get('start_ms', 0))
                ]
                det_lang = cfg['lang_code']
            else:
                raise ValueError('OpenAI Speech-to-Text cần kết nối API hợp lệ và không chạy tự động trong chế độ cục bộ.')

            if self.cancel_ev.is_set():
                return self._finish_cancelled()

            # ── STAGE 05: Căn chỉnh thời gian từng từ ──
            self._emit(5, 66, '05. Căn chỉnh thời gian từng từ (Word-Level Align)…',
                       f'Căn chỉnh biên âm thanh cho {len(raw_cues)} đoạn nhận diện…', len(raw_cues), processed_ms=total_wav_ms, force=True)
            if cfg.get('check_timestamps', True):
                raw_cues = SSE.refine_word_and_cue_timestamps(
                    raw_cues, audio_f32, sr, total_wav_ms, frame_probs=frame_probs, frame_ms=frame_ms
                )

            # ── STAGE 06: Phân biệt nhân vật (tùy chọn §12) & Chia câu thông minh ──
            spk_enabled = bool(cfg.get('speaker_diarization', False)) and (cfg.get('speaker_mode', 'Tự động') != 'Tắt phân biệt người nói')
            diarizer = SSE.OfflineSpeakerDiarizer() if spk_enabled else None
            turn_points = []
            if diarizer is not None and diarizer.status()['available']:
                self._emit(6, 70, '06. Phân tích điểm đổi người nói & chồng giọng…',
                           f"Diarization ({cfg.get('speaker_mode', 'Tự động')}): {diarizer.status()['backend']}", len(raw_cues), force=True)
                _ovs, turn_points = diarizer.detect_overlaps_and_turns(audio_f32, sr=sr, cancel_ev=self.cancel_ev)

            if cfg.get('smart_segmentation', True):
                seg_cfg = {
                    'max_chars_vi': int(cfg.get('max_chars_vi', 40)),
                    'max_chars_cjk': int(cfg.get('max_chars_cjk', 16)),
                    'target_cps_vi': float(cfg.get('target_cps_vi', 19.0)),
                }
                raw_cues = SSE.segment_words_smart(raw_cues, turn_points_ms=turn_points, seg_cfg=seg_cfg)

            diar_info = {'enabled': False, 'speaker_count': 0, 'overlap_count': 0}
            if diarizer is not None:
                diar_info = diarizer.diarize_cues(
                    raw_cues, audio_f32, sr=sr,
                    speaker_mode=cfg.get('speaker_mode', 'Tự động'),
                    cancel_ev=self.cancel_ev,
                )
                self._emit(6, 76, f"06. Phát hiện {diar_info.get('speaker_count', 0)} nhân vật",
                           f"✓ Phân biệt {diar_info.get('speaker_count', 0)} nhân vật (chồng giọng: {diar_info.get('overlap_count', 0)}).",
                           len(raw_cues), speaker_count=diar_info.get('speaker_count', 0), force=True)

            if self.cancel_ev.is_set():
                return self._finish_cancelled()

            # ── STAGE 06B: Đối chiếu OCR tự động (Auto-ROI) & Hợp nhất ASR + OCR (§06, §07, §09) ──
            # Never slow down 'Nhanh' mode with full-video OCR unless user explicitly chose 'Kết hợp OCR và STT'!
            ocr_missing_targets = []
            is_fast_mode = (cfg.get('speed_mode') == 'Nhanh')
            want_ocr_fusion = (
                (source_mode == SOURCE_MODES[3] or (bool(cfg.get('ocr_crosscheck', False)) and not is_fast_mode))
                and bool(meta.get('has_video', False))
                and total_wav_ms <= 600_000
            )
            if want_ocr_fusion and not self.cancel_ev.is_set():
                try:
                    self._emit(6, 74, '06. Đối chiếu phụ đề cứng bằng Smart Auto-ROI OCR…',
                               'Đang tự động tìm vùng phụ đề & đối chiếu ASR + OCR…', len(raw_cues), force=True)
                    ocr_fps = 5.0 if cfg.get('speed_mode') in ('Chính xác cao', 'Chính xác') else 3.0
                    ocr_cues = SSE.extract_hardsub_ocr_cues(
                        src_file,
                        start_ms=int(cfg['src_in_ms']),
                        end_ms=int(cfg['src_in_ms']) + int(cfg['src_dur_ms']),
                        sample_fps=ocr_fps,
                        refine_boundaries=(cfg.get('speed_mode') in ('Chính xác cao', 'Chính xác')),
                        cancel_ev=self.cancel_ev,
                    )
                    if ocr_cues:
                        # Convert absolute OCR timestamps to segment-relative ms for fusion
                        sin = int(cfg['src_in_ms'])
                        rel_ocr = [dict(o, start_ms=max(0, o['start_ms'] - sin), end_ms=max(0, o['end_ms'] - sin)) for o in ocr_cues]
                        fm_label = cfg.get('fusion_mode', FUSION_MODES[0])
                        fm_key = 'asr_first' if 'ASR)' in fm_label and 'OCR' not in fm_label else ('ocr_first' if '(OCR)' in fm_label else 'hybrid')
                        raw_cues, ocr_missing_targets = SSE.fuse_asr_and_ocr_cues(raw_cues, rel_ocr, fusion_mode=fm_key)
                        self._emit(6, 76, f'06. Đã đối chiếu {len(rel_ocr)} câu OCR',
                                   f'✓ Đối chiếu OCR: {len(rel_ocr)} câu (vùng OCR thiếu ASR: {len(ocr_missing_targets)}).', len(raw_cues), force=True)
                except Exception:
                    pass

            # ── STAGE 07: Rà soát câu thiếu & bất thường (Pass 2/3) & Smart Clean STT ──
            rec_info = {'targets': 0, 'recovered': 0, 'abnormal_fixed': 0, 'pass3_used': 0, 'unresolved': 0, 'uncovered_list': []}
            want_pass3 = bool(cfg.get('pass3_high_acc', False)) or (cfg.get('speed_mode') in ('Chính xác cao', 'Chính xác'))
            # In 'Nhanh' mode, keep recovery lean (skip Pass 3 and limit heavy re-scans so speed > 1.0x realtime!)
            if cfg.get('missing_speech_recovery', True) and wm_loaded is not None and total_wav_ms >= 1200 and (not is_fast_mode or len(raw_cues) < 3):
                raw_cues, rec_info = self._run_missing_speech_recovery(
                    wav_path, alt_wav_path, wm_loaded, raw_cues, vad_regions, total_wav_ms,
                    det_lang, cfg['device'], cfg['model_name'],
                    enable_pass3=want_pass3,
                    word_ts=word_ts_on,
                    frame_probs=frame_probs,
                    frame_ms=frame_ms,
                    source_file=src_file,
                    ocr_crosscheck=bool(cfg.get('ocr_crosscheck', False)),
                    extra_ocr_targets=ocr_missing_targets,
                )
                if rec_info['recovered'] > 0:
                    if cfg.get('smart_segmentation', True):
                        raw_cues = SSE.segment_words_smart(raw_cues, turn_points_ms=turn_points)
                    if diarizer is not None and diar_info.get('enabled'):
                        diar_info = diarizer.diarize_cues(raw_cues, audio_f32, sr=sr, speaker_mode=cfg.get('speaker_mode', 'Tự động'), cancel_ev=self.cancel_ev)

            if cfg.get('check_timestamps', True):
                raw_cues = SSE.refine_word_and_cue_timestamps(
                    raw_cues, audio_f32, sr, total_wav_ms, frame_probs=frame_probs, frame_ms=frame_ms
                )

            cleaned, clean_stats = SSE.smart_clean_stt_cues(
                raw_cues,
                enabled=bool(cfg.get('clean_stt', True)),
                protect_short=bool(cfg.get('short_dialogue', True)),
                protect_interjections=bool(cfg.get('protect_interjections', True)),
                deduplicate_overlap=bool(cfg.get('deduplicate', True)),
                audio_f32=audio_f32,
                sr=sr,
                frame_probs=frame_probs,
                frame_ms=frame_ms,
            )

            short_1s = sum(1 for c in cleaned if (c['end_ms'] - c['start_ms']) < 1000)
            short_05s = sum(1 for c in cleaned if (c['end_ms'] - c['start_ms']) < 500)
            rev_cnt = sum(1 for c in cleaned if c.get('status') == 'review')
            self._emit(
                7, 92, '07. Hoàn tất rà soát & làm sạch thông minh',
                f'✓ Tổng {len(cleaned)} câu (ngắn <1s: {short_1s} • khôi phục: {rec_info["recovered"]} • cần kiểm tra: {rev_cnt}).',
                len(cleaned), short_count=short_1s, review_count=rev_cnt,
                recovered_count=rec_info['recovered'], speaker_count=diar_info.get('speaker_count', 0), force=True,
            )

            # ── STAGE 08: Ánh xạ tuyệt đối & Ghi Timeline ──
            self._emit(8, 95, '08. Hoàn thiện & ghi phụ đề vào Timeline…', f'Ánh xạ {len(cleaned)} câu vào Track {cfg["target_track"]}…', len(cleaned), force=True)
            clip_tl_a = int(cfg['tl_start_ms'])
            clip_tl_b = int(cfg['tl_end_ms'])
            src_in_ms = int(cfg['src_in_ms'])
            spd = max(0.25, min(4.0, float(cfg.get('speed', 1.0))))
            aligned = []
            for item in cleaned:
                abs_src_a = src_in_ms + item['start_ms'] + audio_offset_ms
                abs_src_b = src_in_ms + item['end_ms'] + audio_offset_ms
                tl_a = max(clip_tl_a, map_source_to_timeline(abs_src_a, clip_tl_a, src_in_ms, spd))
                tl_b = min(clip_tl_b, map_source_to_timeline(abs_src_b, clip_tl_a, src_in_ms, spd))
                if tl_b <= tl_a:
                    tl_b = min(clip_tl_b, tl_a + 100)
                if tl_b <= tl_a:
                    continue
                # Map word timestamps to timeline coordinates as well
                mapped_words = []
                for w in (item.get('words') or []):
                    wa = max(tl_a, map_source_to_timeline(src_in_ms + w['start_ms'] + audio_offset_ms, clip_tl_a, src_in_ms, spd))
                    wb = min(tl_b, map_source_to_timeline(src_in_ms + w['end_ms'] + audio_offset_ms, clip_tl_a, src_in_ms, spd))
                    mapped_words.append({
                        'id': w.get('id', ''),
                        'text': w.get('text', ''),
                        'start_ms': wa,
                        'end_ms': max(wa + 20, wb),
                        'confidence': w.get('confidence'),
                        'speaker_id': w.get('speaker_id') or item.get('speaker_id', ''),
                    })
                seg_row = SSE.normalize_stt_segment_schema(
                    {
                        'tl_a': tl_a, 'tl_b': tl_b,
                        'src_a': max(0, abs_src_a), 'src_b': max(0, abs_src_b),
                        'text': item['text'], 'raw_text': item.get('raw_text', item['text']),
                        'raw_asr_text': item.get('raw_asr_text', item.get('raw_text', item['text'])),
                        'raw_ocr_text': item.get('raw_ocr_text', ''),
                        'verified_source_text': item.get('verified_source_text', item['text']),
                        'ocr_match_status': item.get('ocr_match_status', 'asr_only'),
                        'confidence': item.get('confidence'), 'status': item.get('status', 'ok'),
                        'reason': item.get('reason', ''),
                        'speaker_id': item.get('speaker_id', ''),
                        'speaker_conf': item.get('speaker_conf'),
                        'words': mapped_words,
                        'is_short': bool(item.get('is_short', (tl_b - tl_a) < 1000)),
                        'recovered': bool(item.get('recovered', False)),
                        'overlap': bool(item.get('overlap', False)),
                        'source_kind': item.get('source_kind', 'stt'),
                    },
                    video_id=video_id,
                    index_no=len(aligned) + 1,
                    source_language=det_lang,
                    model_used=cfg['model_name'],
                    revision=self.session_rev + 1,
                )
                aligned.append(seg_row)

            elapsed = time.monotonic() - self.t_start
            unc_list = rec_info.get('uncovered_list', [])
            usum = SSE.build_unified_stt_summary(
                aligned,
                vad_regions=vad_regions,
                uncovered_list=unc_list,
                recovered_count=rec_info['recovered'],
                elapsed_s=elapsed,
                model_name=cfg['model_name'],
                requested_model=cfg['model_name'],
            )
            payload = {
                'aligned': aligned, 'detected_lang': det_lang, 'elapsed': elapsed,
                'source_name': Path(src_file).name, 'video_id': video_id,
                'model_name': cfg['model_name'], 'requested_model': cfg['model_name'],
                'actual_device': actual_device, 'source_mode': source_mode,
                'target_track': cfg['target_track'], 'tl_a': clip_tl_a, 'tl_b': clip_tl_b,
                'source_clip_id': cfg.get('source_clip_id', ''), 'conflict_mode': cfg.get('conflict_mode', CONFLICT_MODES[0]),
                'protect_manual': bool(cfg.get('protect_manual', True)),
                'auto_update_timeline': bool(cfg.get('auto_update_timeline', True)),
                'total_dur_ms': total_wav_ms,
                'short_under_1s': usum['short_under_1s'],
                'short_under_05s': usum['short_under_05s'],
                'vad_regions_count': len(vad_regions),
                'uncovered_regions': usum['uncovered_regions'],
                'uncovered_vad_list': unc_list,
                'recovered_count': rec_info['recovered'],
                'duplicates_removed': clean_stats.get('removed_overlap_dups', 0),
                'speaker_count': diar_info.get('speaker_count', 0),
                'overlap_count': diar_info.get('overlap_count', 0),
                'audio_quality': audio_q,
                'wav_path': str(wav_path),
                'unified_summary': usum,
            }

            self.ui.q.put(lambda p=payload: self._dispatch_commit(p))
        except Exception as exc:
            self.running = False
            msg = str(exc)
            if msg == '__CANCELLED__' or self.cancel_ev.is_set():
                return self._finish_cancelled()
            self.state = AIR.JobState.FAILED
            self.rt.finish_job('stt', job_id=self.job_id, state=self.state)
            if self.on_error:
                self.ui.q.put(lambda m=msg: self.on_error(m))

    def _dispatch_commit(self, payload):
        try:
            report = self._commit_to_timeline(payload)
            self.running = False
            usum = report.get('unified_summary') or {}
            has_issues = bool(usum.get('has_issues', False)) or (report.get('errors', 0) > 0 or report.get('review', 0) > 0)
            self.state = AIR.JobState.PARTIAL_ERROR if has_issues else AIR.JobState.COMPLETED
            self.rt.finish_job('stt', job_id=self.job_id, state=self.state)
            if self.on_done:
                self.on_done(report)
        except Exception as exc:
            self.running = False
            self.state = AIR.JobState.FAILED
            self.rt.finish_job('stt', job_id=self.job_id, state=self.state)
            if self.on_error:
                self.on_error(str(exc))

    def _finish_cancelled(self):
        self.running = False
        self.state = AIR.JobState.READY
        self.cancel_mgr.terminate_children()
        self.rt.finish_job('stt', job_id=self.job_id, state=AIR.JobState.READY)
        if self.on_error:
            self.ui.q.put(lambda: self.on_error('__CANCELLED__'))

    def _commit_to_timeline(self, payload):
        ui = self.ui
        m = ui.m
        if self.session_file and m.get('file', '') != self.session_file:
            raise ValueError('Video trong phiên đã thay đổi trong lúc chạy STT — đã hủy ghi để bảo vệ dữ liệu.')
        src_cid = payload['source_clip_id']
        if src_cid and not any(c['id'] == src_cid for c in m.get('clips', [])):
            raise ValueError('Clip nguồn đã bị xóa khỏi Timeline — đã hủy ghi kết quả cũ.')

        target_track = payload['target_track']
        if payload['conflict_mode'] == CONFLICT_MODES[3]:
            used = {c['k'] for c in m.get('clips', [])}
            for cand in ('S1', 'S2', 'T1'):
                if cand not in used and cand not in m.get('locked', []):
                    target_track = cand
                    break

        if target_track in m.get('locked', []):
            raise ValueError(f'Track đích {target_track} đang bị khóa. Mở khóa trước khi ghi phụ đề.')

        aligned = payload['aligned']
        tl_a, tl_b = payload['tl_a'], payload['tl_b']
        protect_manual = payload['protect_manual']
        # Both 'Quét và sửa toàn bộ phụ đề thông minh' (0) and 'Thay thế phụ đề...' (2) replace AI clips while preserving manual edits!
        replace_mode = (payload['conflict_mode'] in (CONFLICT_MODES[0], CONFLICT_MODES[2]))

        added = 0
        review_cnt = 0
        skipped = 0

        if payload.get('auto_update_timeline', True):
            ui.mark()  # Single atomic Undo step!
            if replace_mode:
                for c in list(m['clips']):
                    if c['k'] != target_track:
                        continue
                    if protect_manual and c.get('manual'):
                        continue
                    if _overlap(c['a'], c['b'], tl_a, tl_b):
                        m['clips'].remove(c)

            for row in aligned:
                existing_hit = any(
                    c['k'] == target_track and _overlap(c['a'], c['b'], row['tl_a'], row['tl_b'])
                    and (c.get('manual') if protect_manual else (not replace_mode))
                    for c in m['clips']
                )
                if existing_hit:
                    skipped += 1
                    continue
                spk_id = row.get('speaker_id') or 'SPEAKER_01'
                nc = clip(
                    target_track, row['tl_a'], row['tl_b'], row['text'],
                    raw_text=row['raw_text'],
                    segment_id=row.get('segment_id', ''),
                    video_id=row.get('video_id', payload.get('video_id', '')),
                    source_language=row.get('source_language', payload.get('detected_lang', 'auto')),
                    raw_asr_text=row.get('raw_asr_text', row['raw_text']),
                    raw_ocr_text=row.get('raw_ocr_text', ''),
                    verified_source_text=row.get('verified_source_text', row['text']),
                    ocr_match_status=row.get('ocr_match_status', 'asr_only'),
                    model_used=row.get('model_used', payload.get('model_name', '')),
                    role=spk_id,
                    speaker_id=spk_id,
                    speaker_conf=row.get('speaker_conf'),
                    words=row.get('words', []),
                    source_clip_id=src_cid,
                    source_start=row['src_a'],
                    source_end=row['src_b'],
                    confidence=row['confidence'],
                    stt_status=row['status'],
                    stt_reason=row['reason'],
                    is_short=row.get('is_short', False),
                    recovered=row.get('recovered', False),
                    overlap=row.get('overlap', False),
                    source_kind=row.get('source_kind', 'stt'),
                    ai_generated=True,
                    manual=False,
                    revision=self.session_rev + 1,
                )
                m['clips'].append(nc)
                added += 1
                if row['status'] == 'review':
                    review_cnt += 1

            if target_track in m.get('hidden', []):
                m['hidden'].remove(target_track)
            # Enforce zero same-speaker timestamp overlaps on Timeline S1 (§05)
            import subtitle_recovery_engine as _SRE
            trk_clips = [c for c in m['clips'] if c.get('k') == target_track]
            oth_clips = [c for c in m['clips'] if c.get('k') != target_track]
            res_trk, _ov_fix, _dup_rm = _SRE.resolve_same_speaker_overlaps(trk_clips, total_dur_ms=max(payload.get('tl_b', 0), int(m.get('dur', 0))))
            m['clips'] = oth_clips + res_trk
            if hasattr(ui, 'commit_ai_batch'):
                ui.commit_ai_batch(tracks_changed=[target_track], preserve_playhead=True, keep_player_running=True)
            else:
                if hasattr(ui, 'tl_actions'):
                    ui.tl_actions.bump_revision()
                ui.update()
            ui.status(f'✓ Đã ghi {added} câu phụ đề vào Track {target_track}')
        else:
            review_cnt = sum(1 for r in aligned if r['status'] == 'review')

        tot_s = max(0.01, payload.get('total_dur_ms', 0) / 1000.0)
        el_s = max(0.01, float(payload['elapsed']))
        return {
            'source': payload['source_name'],
            'video_id': payload.get('video_id', ''),
            'source_mode': payload.get('source_mode', SOURCE_MODES[0]),
            'model': payload['model_name'],
            'requested_model': payload.get('requested_model', payload['model_name']),
            'actual_device': payload.get('actual_device', ''),
            'language': payload['detected_lang'],
            'track': target_track,
            'total_dur_ms': payload.get('total_dur_ms', 0),
            'total': len(aligned),
            'added': added,
            'short_under_1s': payload.get('short_under_1s', 0),
            'short_under_05s': payload.get('short_under_05s', 0),
            'vad_regions_count': payload.get('vad_regions_count', 0),
            'uncovered_regions': payload.get('uncovered_regions', 0),
            'uncovered_vad_list': payload.get('uncovered_vad_list', []),
            'recovered_count': payload.get('recovered_count', 0),
            'duplicates_removed': payload.get('duplicates_removed', 0),
            'review': review_cnt,
            'speaker_count': payload.get('speaker_count', 0),
            'overlap_count': payload.get('overlap_count', 0),
            'skipped': skipped,
            'errors': 0,
            'elapsed': payload['elapsed'],
            'speed_x': round(tot_s / el_s, 2),
            'audio_quality': payload.get('audio_quality', {}),
            'wav_path': payload.get('wav_path', ''),
            'unified_summary': payload.get('unified_summary') or SSE.build_unified_stt_summary(
                aligned,
                vad_regions=[None] * int(payload.get('vad_regions_count', 0)),
                uncovered_list=payload.get('uncovered_vad_list', []),
                recovered_count=payload.get('recovered_count', 0),
                elapsed_s=payload['elapsed'],
                model_name=payload['model_name'],
                requested_model=payload.get('requested_model', payload['model_name']),
            ),
        }


def scan_track_anomalies(m, track='S1'):
    """Run SubtitleQualityValidator on existing Timeline subtitle clips (e.g. S1) to detect
    abnormal 1-char 25s clips, low text density, invalid/overlapping timestamps (§09, §15)."""
    cues = C.subtitles(m, track)
    norm = [{'start_ms': int(c['a']), 'end_ms': int(c['b']), 'text': c.get('text', ''), 'clip_id': c['id']} for c in cues]
    anoms = SSE.SubtitleQualityValidator.validate_cues(norm)
    for a in anoms:
        ci = a['cue_index']
        if 0 <= ci < len(cues):
            a['clip'] = cues[ci]
            cues[ci]['stt_status'] = 'review'
            cues[ci]['stt_reason'] = a['reason']
    return anoms


def retranscribe_region_sync(ui, model_path, device, wav_path, start_ms, end_ms, lang_code='auto', pad_ms=450):
    """Re-transcribe ONLY a single suspicious/selected region [start_ms, end_ms] without re-running the whole video.
    Automatically splits long abnormal regions (> 9s, e.g. 25s 1-char clip) into overlapping 8s windows (§10, §11, §15)."""
    if not wav_path or not Path(wav_path).is_file():
        raise ValueError('Không tìm thấy tệp âm thanh 16kHz để nhận diện lại đoạn này.')
    rt = AIR.get_runtime(ui)
    prof = rt.scheduler.recommend_stt_profile(speed_mode='Chính xác', user_device=device)
    from faster_whisper import WhisperModel
    dev = prof['device']
    ctype = prof['compute_type']
    cache_key = ('fw', model_path, dev, ctype)
    wm = AIR.GLOBAL_MODELS.get(cache_key) or _MODEL_CACHE.get(cache_key)
    if wm is None:
        wm = WhisperModel(model_path, device=dev, compute_type=ctype, local_files_only=True)
        AIR.GLOBAL_MODELS.put(cache_key, wm, domain='stt', vram_mb=(1800 if dev == 'cuda' else 0))
        _MODEL_CACHE[cache_key] = wm

    aud, sr = SSE.read_wav_mono_f32(wav_path)
    tot_ms = int(round((len(aud) / float(max(1, sr))) * 1000.0))
    wins = SSE.split_recovery_windows(int(start_ms), int(end_ms), tot_ms, max_window_ms=9000, step_ms=7500, pad_ms=int(pad_ms))
    lang = None if (not lang_code or lang_code == 'auto') else lang_code
    collected = []
    with tempfile.TemporaryDirectory(prefix='tunvn_stt_single_') as td:
        for wi, w in enumerate(wins):
            dec_a, dec_b = int(w['decode_start_ms']), int(w['decode_end_ms'])
            abs_a, abs_b = int(w['absolute_start_ms']), int(w['absolute_end_ms'])
            sl = Path(td) / f'region_w{wi}.wav'
            if not SSE.write_wav_slice(wav_path, sl, dec_a, dec_b):
                continue
            segs, _ = wm.transcribe(
                str(sl),
                language=lang,
                task='transcribe',
                beam_size=5,
                temperature=0.0,
                word_timestamps=True,
                vad_filter=False,
                condition_on_previous_text=False,
                no_speech_threshold=0.72,
            )
            extracted = STTJobRunner._extract_segments_with_words(segs, offset_ms=dec_a)
            for seg in extracted:
                mid = 0.5 * (seg['start_ms'] + seg['end_ms'])
                if (abs_a - 150) <= mid <= (abs_b + 150):
                    if not any(_overlap(seg['start_ms'], seg['end_ms'], ex['start_ms'], ex['end_ms']) and seg['text'].strip() == ex['text'].strip() for ex in collected):
                        collected.append(seg)
    if collected:
        collected = SSE.segment_words_smart(collected)
        collected = SSE.refine_word_and_cue_timestamps(collected, aud, sr, tot_ms)
    return collected


class ManualSTTDialog(tk.Toplevel):
    """3-Zone Theme-Synced Manual STT Window with background minimize & full state machine (§02, §14, §17)."""

    def __init__(self, ui, target_clip=None):
        self.ui = ui
        self.tm = ui.tm
        p = self.tm.colors
        super().__init__(ui.r, bg=p['modal_bg'])
        self.title('🎙 Bóc phụ đề thủ công (STT) — TunVN')
        self.transient(ui.r)
        self._theme_manager = self.tm
        self.tm.register(self, bg='modal_bg')
        self.tm.track_window(self)

        sw, sh = ui.r.winfo_screenwidth(), ui.r.winfo_screenheight()
        dw, dh = min(680, sw - 40), min(720, sh - 70)
        x = max(12, ui.r.winfo_rootx() + (ui.r.winfo_width() - dw) // 2)
        y = max(12, ui.r.winfo_rooty() + (ui.r.winfo_height() - dh) // 2)
        self.geometry(f'{dw}x{dh}+{x}+{y}')
        self.minsize(580, 560)

        self.target_clip = target_clip
        self.external_file = ''
        self.prefs = load_stt_prefs()
        self.runner = None
        self.state = 'idle'  # idle | running | stopped | done | partial | failed
        self.last_report = None
        self.last_error = ''
        self._models_list = []

        self._init_vars()
        self._build_ui()
        self._refresh_source_info()
        self._refresh_models()
        self._set_state('idle')
        if hasattr(self.tm, 'subscribe'):
            self.tm.subscribe(self._on_theme_changed, owner=self)
        self.protocol('WM_DELETE_WINDOW', self._on_close_btn)
        self.bind('<Escape>', lambda _e: self._on_close_btn())

    def _init_vars(self):
        pr = self.prefs
        default_scope = 'Clip đang chọn' if self.target_clip is not None else 'Toàn bộ video'
        self.v_source_kind = tk.StringVar(value='Clip đang chọn trên Timeline' if self.target_clip else 'Video đang mở (V1)')
        self.v_stream = tk.StringVar(value='Luồng 0')
        self.v_scope = tk.StringVar(value=default_scope)
        self.v_custom_from = tk.StringVar(value='00:00')
        self.v_custom_to = tk.StringVar(value=E.stamp(self.ui.m.get('dur', 0))[3:8])
        self.v_lang = tk.StringVar(value=pr.get('language', LANGUAGES[0][0]))
        self.v_engine = tk.StringVar(value=pr.get('engine', ENGINES[0]))
        self.v_model = tk.StringVar(value='')
        self.v_device = tk.StringVar(value='CUDA (GPU)' if getattr(self.ui.hw_accel, 'has_nvidia', False) else 'CPU')
        self.v_track = tk.StringVar(value=pr.get('target_track', 'S1'))
        self.v_conflict = tk.StringVar(value=pr.get('conflict_mode', CONFLICT_MODES[0]))
        self.v_clean = tk.BooleanVar(value=bool(pr.get('clean_stt', True)))
        self.v_protect_manual = tk.BooleanVar(value=bool(pr.get('protect_manual', True)))
        self.v_save_def = tk.BooleanVar(value=bool(pr.get('save_default', False)))
        self.v_auto_close = tk.BooleanVar(value=bool(pr.get('auto_close', False)))

    def _build_ui(self):
        p = self.tm.colors
        # Header
        hdr = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        hdr.pack(fill='x')
        self._hdr = hdr
        tk.Label(hdr, text='🎙  Bóc phụ đề thủ công (STT)', bg=p['header_bg'], fg=p['text_primary'],
                 font=('Segoe UI Semibold', -14)).pack(side='left')
        self.state_badge = tk.Label(hdr, text='Sẵn sàng', bg=p['accent_bg'], fg=p['accent'],
                                    font=('Segoe UI Semibold', -10), padx=8, pady=2)
        self.state_badge.pack(side='right')

        # Footer (fixed bottom — Zone C)
        self.footer = tk.Frame(self, bg=p['header_bg'], padx=14, pady=10)
        self.footer.pack(side='bottom', fill='x')
        chk_wrap = tk.Frame(self.footer, bg=p['header_bg'])
        chk_wrap.pack(side='left')
        self._chk_wrap = chk_wrap
        tk.Checkbutton(
            chk_wrap, text='Lưu cấu hình mặc định', variable=self.v_save_def,
            bg=p['header_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
            activebackground=p['header_bg'], font=('Segoe UI', -10),
        ).pack(anchor='w')
        tk.Checkbutton(
            chk_wrap, text='Tự động đóng khi hoàn thành', variable=self.v_auto_close,
            bg=p['header_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'],
            activebackground=p['header_bg'], font=('Segoe UI', -10),
        ).pack(anchor='w')
        self.btn_bar = tk.Frame(self.footer, bg=p['header_bg'])
        self.btn_bar.pack(side='right')

        # Scrollable main body (Zone A + Zone B)
        body = tk.Frame(self, bg=p['modal_bg'], padx=14, pady=8)
        body.pack(fill='both', expand=True)
        self._body = body

        # ZONE A: Source, Scope, Model & Target Track
        za = tk.LabelFrame(body, text=' A. Nguồn Audio/Video & Track phụ đề đích ', bg=p['secondary_panel_bg'],
                           fg=p['accent'], font=('Segoe UI Semibold', -10), padx=10, pady=8, bd=1)
        za.pack(fill='x', pady=(0, 8))
        self._za = za

        def row(lbl):
            r = tk.Frame(za, bg=p['secondary_panel_bg'])
            r.pack(fill='x', pady=3)
            tk.Label(r, text=lbl, width=18, anchor='w', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -11)).pack(side='left')
            return r

        r_src = row('Nguồn Audio/Video')
        self.cb_src = ttk.Combobox(r_src, textvariable=self.v_source_kind,
                                   values=['Video đang mở (V1)', 'Clip đang chọn trên Timeline', 'Tệp ngoài...'],
                                   state='readonly', width=28)
        self.cb_src.pack(side='left', fill='x', expand=True)
        self.cb_src.bind('<<ComboboxSelected>>', lambda _e: self._on_source_kind_change())
        tk.Button(r_src, text='Chọn tệp…', command=self._pick_external_file,
                  bg=p['card_bg'], fg=p['text_primary'], bd=0, padx=8, pady=2, cursor='hand2').pack(side='left', padx=(6, 0))

        self.meta_lbl = tk.Label(za, text='', bg=p['secondary_panel_bg'], fg=p['text_muted'],
                                 font=('Segoe UI', -10), anchor='w', justify='left')
        self.meta_lbl.pack(fill='x', pady=(0, 4))

        r_sc = row('Phạm vi xử lý')
        self.cb_scope = ttk.Combobox(r_sc, textvariable=self.v_scope, values=list(SCOPES), state='readonly', width=24)
        self.cb_scope.pack(side='left')
        self.cb_scope.bind('<<ComboboxSelected>>', lambda _e: self._refresh_source_info())
        self.range_lbl = tk.Label(r_sc, text='', bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -10))
        self.range_lbl.pack(side='left', padx=(10, 0))

        r_lg = row('Ngôn ngữ nói')
        ttk.Combobox(r_lg, textvariable=self.v_lang, values=[x[0] for x in LANGUAGES], state='readonly', width=24).pack(side='left')
        tk.Label(r_lg, text='Thiết bị:', bg=p['secondary_panel_bg'], fg=p['text_secondary'], font=('Segoe UI', -10)).pack(side='left', padx=(10, 4))
        ttk.Combobox(r_lg, textvariable=self.v_device, values=['CPU', 'CUDA (GPU)'], state='readonly', width=12).pack(side='left')

        r_eng = row('Phương thức STT')
        self.cb_eng = ttk.Combobox(r_eng, textvariable=self.v_engine, values=list(ENGINES), state='readonly', width=32)
        self.cb_eng.pack(side='left', fill='x', expand=True)
        self.cb_eng.bind('<<ComboboxSelected>>', lambda _e: self._refresh_models())

        r_mod = row('Model STT')
        self.cb_mod = ttk.Combobox(r_mod, textvariable=self.v_model, state='readonly', width=36)
        self.cb_mod.pack(side='left', fill='x', expand=True)

        r_trk = row('Ghi vào Track')
        ttk.Combobox(r_trk, textvariable=self.v_track, values=['S1', 'S2', 'T1'], state='readonly', width=8).pack(side='left')
        ttk.Combobox(r_trk, textvariable=self.v_conflict, values=list(CONFLICT_MODES), state='readonly', width=30).pack(side='left', fill='x', expand=True, padx=(8, 0))

        r_opt = tk.Frame(za, bg=p['secondary_panel_bg'])
        r_opt.pack(fill='x', pady=(4, 0))
        tk.Checkbutton(r_opt, text='Clean STT (Lọc nhiễu/lặp, giữ nguyên nghĩa)', variable=self.v_clean,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['secondary_panel_bg']).pack(side='left')
        tk.Checkbutton(r_opt, text='Bảo vệ câu sửa thủ công', variable=self.v_protect_manual,
                       bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'],
                       activebackground=p['secondary_panel_bg']).pack(side='right')

        # ZONE B: Progress 6-Step & Log / Completion Summary
        zb = tk.LabelFrame(body, text=' B. Tiến trình 6 bước & Nhật ký xử lý ', bg=p['secondary_panel_bg'],
                           fg=p['accent'], font=('Segoe UI Semibold', -10), padx=10, pady=8, bd=1)
        zb.pack(fill='both', expand=True)
        self._zb = zb

        p_top = tk.Frame(zb, bg=p['secondary_panel_bg'])
        p_top.pack(fill='x')
        self.stage_lbl = tk.Label(p_top, text='Chờ bắt đầu — chưa chạy tác vụ STT nào.', bg=p['secondary_panel_bg'],
                                  fg=p['text_primary'], font=('Segoe UI Semibold', -11), anchor='w')
        self.stage_lbl.pack(side='left', fill='x', expand=True)
        self.pct_lbl = tk.Label(p_top, text='0%', bg=p['secondary_panel_bg'], fg=p['accent'], font=('Segoe UI Semibold', -11))
        self.pct_lbl.pack(side='right')

        self.pb = ttk.Progressbar(zb, mode='determinate', maximum=100, value=0)
        self.pb.pack(fill='x', pady=(4, 4))

        self.stats_lbl = tk.Label(zb, text='Thời gian: 0.0s  •  Số câu nhận diện: 0', bg=p['secondary_panel_bg'],
                                  fg=p['text_muted'], font=('Segoe UI', -10), anchor='w')
        self.stats_lbl.pack(fill='x', pady=(0, 4))

        # Completion banner (hidden until done)
        self.done_card = tk.Frame(zb, bg=p['accent_bg'], padx=10, pady=8, highlightthickness=1, highlightbackground=p['status_ok'])
        self.done_title = tk.Label(self.done_card, text='', bg=p['accent_bg'], fg=p['status_ok'], font=('Segoe UI Semibold', -12), anchor='w')
        self.done_title.pack(fill='x')
        self.done_body = tk.Label(self.done_card, text='', bg=p['accent_bg'], fg=p['text_primary'], font=('Segoe UI', -10), anchor='w', justify='left')
        self.done_body.pack(fill='x', pady=(4, 0))

        self.log_box = tk.Text(zb, height=8, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                               font=('Consolas', -10), wrap='word', state='disabled')
        self.log_box.pack(fill='both', expand=True, pady=(4, 0))

    def _log(self, msg):
        if not msg:
            return
        self.log_box.config(state='normal')
        self.log_box.insert('end', msg + '\n')
        self.log_box.see('end')
        self.log_box.config(state='disabled')

    def _on_source_kind_change(self):
        if self.v_source_kind.get() == 'Tệp ngoài...' and not self.external_file:
            self._pick_external_file()
        self._refresh_source_info()

    def _pick_external_file(self):
        p = fd.askopenfilename(parent=self, filetypes=[('Audio / Video', '*.mp4 *.mov *.mkv *.webm *.wav *.mp3 *.m4a *.flac')])
        if p:
            self.external_file = p
            self.v_source_kind.set('Tệp ngoài...')
            self._refresh_source_info()

    def _resolve_source_and_range(self):
        m = self.ui.m
        c = self.target_clip
        if c is None:
            cur = self.ui.current()
            if cur and cur['k'] in ('V1', 'A2', 'A3'):
                c = cur
        if self.v_source_kind.get() == 'Tệp ngoài...' and self.external_file:
            src = self.external_file
            tl_a, tl_b = 0, max(1000, m.get('dur', 1000))
            src_in, spd, cid = 0, 1.0, ''
        elif self.v_scope.get() == 'Clip đang chọn' and c is not None:
            src = c.get('file') or m.get('file', '')
            tl_a, tl_b = int(c['a']), int(c['b'])
            src_in = max(0, int(c.get('offset', 0)) + int(c.get('audio_offset', 0)))
            spd = max(0.25, min(4.0, float(c.get('speed', 1.0))))
            cid = c['id']
        else:
            src = m.get('file', '')
            tl_a, tl_b = 0, int(m.get('dur', 0))
            src_in, spd, cid = 0, 1.0, ''
        src_dur = max(100, round((tl_b - tl_a) * spd))
        return src, tl_a, tl_b, src_in, src_dur, spd, cid

    def _refresh_source_info(self):
        src, tl_a, tl_b, _sin, _sdur, spd, _cid = self._resolve_source_and_range()
        self.range_lbl.config(text=f'{E.stamp(tl_a)} → {E.stamp(tl_b)}  ({spd:g}×)')
        if not src:
            self.meta_lbl.config(text='Chưa có video/audio nguồn. Hãy mở video hoặc chọn tệp ngoài.')
            return
        meta = probe_audio_metadata(src)
        if not meta['ok']:
            self.meta_lbl.config(text=f"⚠ {meta['error']}", fg=self.tm.colors['status_err'])
        else:
            s0 = meta['streams'][0]
            self.meta_lbl.config(
                text=f"Tệp: {meta['name']}  •  {E.stamp(meta['dur_ms'])}  •  {meta['format']}  •  Audio: {s0['codec'].upper()} {s0['sample_rate']}Hz {s0['channels']}ch ({len(meta['streams'])} luồng)",
                fg=self.tm.colors['text_muted'],
            )

    def _refresh_models(self):
        self._models_list = discover_models(self.v_engine.get(), self.ui)
        labels = [m['label'] for m in self._models_list]
        self.cb_mod['values'] = labels
        # Prefer saved model or small/base/turbo ready model
        pick = next((m['label'] for m in self._models_list if m['name'] == self.prefs.get('model') and m['ready']), None)
        if not pick:
            pick = next((m['label'] for m in self._models_list if m['ready']), labels[0] if labels else '')
        self.v_model.set(pick)

    def _selected_model(self):
        lbl = self.v_model.get()
        return next((m for m in self._models_list if m['label'] == lbl), None)

    def _set_state(self, st):
        self.state = st
        p = self.tm.colors
        for w in self.btn_bar.winfo_children():
            w.destroy()

        def mk(text, cmd, accent=False, danger=False, outline=False):
            if danger:
                bg, fg, hl = p['status_err'], '#FFFFFF', 0
            elif accent:
                bg, fg, hl = p['accent'], p['active_button_text'], 0
            elif outline:
                bg, fg, hl = p['header_bg'], p['text_primary'], 1
            else:
                bg, fg, hl = p['card_bg'], p['text_primary'], 0
            b = tk.Button(
                self.btn_bar, text=text, command=cmd, bg=bg, fg=fg,
                activebackground=p['accent_hover'] if accent else p['hover_bg'],
                activeforeground=p['active_button_text'] if accent else p['text_primary'],
                bd=0, highlightthickness=hl, highlightbackground=p['border_primary'],
                padx=14, pady=8, cursor='hand2', font=('Segoe UI Semibold', -11),
            )
            b.pack(side='left', padx=(8, 0))
            return b

        badge_map = {
            'idle': ('Sẵn sàng', p['accent_bg'], p['accent']),
            'running': ('Đang chạy STT…', p['accent_bg'], p['accent']),
            'stopped': ('Đã dừng', p['card_bg'], p['status_warn']),
            'done': ('✓ Hoàn tất', p['accent_bg'], p['status_ok']),
            'partial': ('Hoàn thành một phần', p['card_bg'], p['status_warn']),
            'failed': ('Thất bại', p['card_bg'], p['status_err']),
        }
        bt, bbg, bfg = badge_map.get(st, badge_map['idle'])
        self.state_badge.config(text=bt, bg=bbg, fg=bfg)

        if st == 'idle':
            self.done_card.pack_forget()
            mk('Đóng', self._on_close_btn)
            mk('Bắt đầu bóc phụ đề', self.start_stt, accent=True)
        elif st == 'running':
            self.done_card.pack_forget()
            mk('Thu nhỏ chạy nền', self.withdraw)
            mk('Dừng', self.stop_stt, danger=True)
        elif st == 'stopped':
            mk('Đóng', self._on_close_btn)
            mk('Bóc lại toàn bộ', self.start_stt, outline=True)
        elif st == 'done':
            trk = (self.last_report or {}).get('track') or self.v_track.get()
            n_real = len(C.subtitles(self.ui.m, trk)) or int((self.last_report or {}).get('added', 0))
            mk('Đóng', self._on_close_btn)
            mk('Bóc lại toàn bộ', self._reboc_all, outline=True)
            mk(f'Dịch toàn bộ {n_real} dòng', self._open_translate_after_stt, accent=True)
        elif st == 'partial':
            mk('Đóng', self._on_close_btn)
            mk('Bóc lại toàn bộ', self._reboc_all, outline=True)
            mk('Dịch toàn bộ', self._open_translate_after_stt, accent=True)
        elif st == 'failed':
            mk('Đóng', self._on_close_btn)
            mk('Thử lại', self.start_stt, accent=True)

    def _reboc_all(self):
        """Re-run STT across full scope safely (never duplicates, respects protect_manual)."""
        self.v_conflict.set('Ghi đè Track hiện tại' if 'Ghi đè Track hiện tại' in CONFLICT_MODES else CONFLICT_MODES[0])
        self.start_stt()

    def _open_translate_after_stt(self):
        """Open DM Manual Translator pre-configured with the extracted Track & ALL TRACK scope (never auto-starts)."""
        trk = (self.last_report or {}).get('track') or self.v_track.get()
        cues = C.subtitles(self.ui.m, trk)
        first_c = cues[0] if cues else None
        self._on_close_btn()
        import translator_studio as TR
        dlg = TR.open_manual_translator(self.ui, target_clip=first_c)
        if dlg and dlg.winfo_exists():
            dlg.v_src.set(trk)
            dlg._refresh_tracks()
            dlg.v_scope.set('Toàn bộ Track')
            dlg._update_scope_ui()
            dlg._refresh_sample_preview()

    def start_stt(self):
        if self.runner and self.runner.running:
            return
        src, tl_a, tl_b, src_in, src_dur, spd, cid = self._resolve_source_and_range()
        if not src:
            mb.showwarning('Thiếu nguồn', 'Hãy mở video hoặc chọn tệp audio/video trước.', parent=self)
            return
        mod = self._selected_model()
        if not mod or not mod['ready']:
            mb.showwarning('Model chưa sẵn sàng', f"Model đang chọn chưa sẵn sàng ({mod['status'] if mod else 'Chưa chọn'}).", parent=self)
            return
        if self.v_save_def.get():
            save_stt_prefs({
                'language': self.v_lang.get(), 'engine': self.v_engine.get(), 'model': mod['name'],
                'device': self.v_device.get(), 'target_track': self.v_track.get(),
                'conflict_mode': self.v_conflict.get(), 'clean_stt': bool(self.v_clean.get()),
                'protect_manual': bool(self.v_protect_manual.get()), 'save_default': True,
                'auto_close': bool(self.v_auto_close.get()),
            })

        lang_code = dict(LANGUAGES).get(self.v_lang.get(), 'auto')
        cfg = {
            'source_file': src, 'stream_idx': 0,
            'tl_start_ms': tl_a, 'tl_end_ms': tl_b,
            'src_in_ms': src_in, 'src_dur_ms': src_dur, 'speed': spd,
            'source_clip_id': cid,
            'lang_code': lang_code, 'engine': self.v_engine.get(),
            'model_name': mod['name'], 'model_path': mod['path'],
            'device': self.v_device.get(), 'target_track': self.v_track.get(),
            'conflict_mode': self.v_conflict.get(), 'clean_stt': bool(self.v_clean.get()),
            'protect_manual': bool(self.v_protect_manual.get()),
        }
        self.log_box.config(state='normal')
        self.log_box.delete('1.0', 'end')
        self.log_box.config(state='disabled')
        self.pb['value'] = 0
        self.pct_lbl.config(text='0%')
        self._set_state('running')
        self.runner = STTJobRunner(self.ui, cfg, on_progress=self._on_progress, on_done=self._on_done, on_error=self._on_error)
        self.runner.start()

    def stop_stt(self):
        if self.runner and self.runner.running:
            self.runner.cancel()
            self._log('Đang yêu cầu dừng tác vụ STT…')

    def _on_progress(self, _step, pct, stage, log_msg, count, elapsed):
        if not self.winfo_exists():
            return
        self.pb['value'] = pct
        self.pct_lbl.config(text=f'{pct}%')
        self.stage_lbl.config(text=stage)
        self.stats_lbl.config(text=f'Thời gian: {elapsed:.1f}s  •  Số câu nhận diện: {count}')
        if log_msg:
            self._log(log_msg)

    def _on_done(self, report):
        self.last_report = report
        if not self.winfo_exists():
            return
        self.pb['value'] = 100
        self.pct_lbl.config(text='100%')
        tot = int(report.get('total', 0))
        added = int(report.get('added', 0))
        trk = report.get('track', self.v_track.get())
        self.stage_lbl.config(text=f"✓ Bóc phụ đề hoàn tất — Đã cập nhật {added}/{tot} câu vào Track {trk}")
        self.stats_lbl.config(text=f"Thời gian: {report['elapsed']:.1f}s  •  Tổng số câu: {tot}  •  Đã ghi: {added}")
        self.done_title.config(text='✓ Bóc phụ đề hoàn tất')
        self.done_body.config(text=(
            f"✓ Đã cập nhật {added}/{tot} câu vào Timeline (Track {trk})\n"
            f"✓ Sẵn sàng chỉnh sửa  •  Nguồn: {report['source']}  •  Model: {report['model']}"
        ))
        self.done_card.pack(fill='x', pady=(6, 4), before=self.log_box)
        self._log(f"✓ Hoàn tất 6/6 bước trong {report['elapsed']:.1f}s — Track {trk} (+{added}/{tot} câu).")
        is_clean_ok = (int(report.get('errors', 0)) == 0 and added > 0)
        if hasattr(self.ui, 'ai_recovery') and self.ui.ai_recovery is not None:
            try:
                sm = self.ui.ai_recovery.audit_after_task(
                    'stt', total_items=tot, model=str(report.get('model', '')),
                    elapsed_s=float(report.get('elapsed', 0.0)), track_id=trk,
                )
                if sm.failed_count > 0:
                    is_clean_ok = False
            except Exception:
                pass
        self._set_state('done' if is_clean_ok else 'partial')
        if self.v_auto_close.get() and is_clean_ok:
            self.after(250, self._on_close_btn)

    def _on_error(self, err):
        self.last_error = err
        if not self.winfo_exists():
            return
        if err == '__CANCELLED__':
            self.stage_lbl.config(text='Đã dừng theo yêu cầu người dùng.')
            self._log('■ Đã dừng STT — không ghi dữ liệu dở dang.')
            self._set_state('stopped')
        else:
            self.stage_lbl.config(text='Lỗi khi bóc phụ đề STT.')
            self._log('✖ Lỗi: ' + err)
            self._set_state('failed')

    def _on_theme_changed(self, _tm=None):
        """Live ThemeManager sync for the entire STT dialog without flicker or resize."""
        if not self.winfo_exists():
            return
        p = self.tm.colors
        try:
            self.configure(bg=p['modal_bg'])
            self._body.configure(bg=p['modal_bg'])
            for w in (self._hdr, self.footer, self._chk_wrap, self.btn_bar):
                w.configure(bg=p['header_bg'])
            for w in self._hdr.winfo_children():
                if w is not self.state_badge and isinstance(w, tk.Label):
                    w.configure(bg=p['header_bg'], fg=p['text_primary'])
            for w in self._chk_wrap.winfo_children():
                if isinstance(w, tk.Checkbutton):
                    w.configure(bg=p['header_bg'], fg=p['text_secondary'], selectcolor=p['input_bg'], activebackground=p['header_bg'])

            def _walk_zone(widget):
                cls = widget.winfo_class()
                if cls == 'Labelframe':
                    widget.configure(bg=p['secondary_panel_bg'], fg=p['accent'])
                elif cls == 'Frame':
                    if widget is self.done_card:
                        widget.configure(bg=p['accent_bg'], highlightbackground=p['status_ok'])
                    else:
                        widget.configure(bg=p['secondary_panel_bg'])
                elif cls == 'Label':
                    if widget is self.done_title:
                        widget.configure(bg=p['accent_bg'], fg=p['status_ok'])
                    elif widget is self.done_body:
                        widget.configure(bg=p['accent_bg'], fg=p['text_primary'])
                    elif widget is self.pct_lbl or widget is self.range_lbl:
                        widget.configure(bg=p['secondary_panel_bg'], fg=p['accent'])
                    elif widget is self.meta_lbl or widget is self.stats_lbl:
                        widget.configure(bg=p['secondary_panel_bg'], fg=p['text_muted'])
                    else:
                        widget.configure(bg=p['secondary_panel_bg'], fg=p['text_primary'])
                elif cls == 'Checkbutton':
                    widget.configure(bg=p['secondary_panel_bg'], fg=p['text_primary'], selectcolor=p['input_bg'], activebackground=p['secondary_panel_bg'])
                elif cls == 'Entry':
                    widget.configure(bg=p['input_bg'], fg=p['text_primary'], insertbackground=p['text_primary'])
                elif cls == 'Text':
                    widget.configure(bg=p['input_bg'], fg=p['text_primary'])
                elif cls == 'Button':
                    widget.configure(bg=p['card_bg'], fg=p['text_primary'], activebackground=p['hover_bg'])
                for ch in widget.winfo_children():
                    _walk_zone(ch)

            _walk_zone(self._za)
            _walk_zone(self._zb)
            self._set_state(self.state)
        except Exception:
            pass

    def _on_close_btn(self):
        if self.runner and self.runner.running:
            self.withdraw()
            self.ui.status('STT đang chạy nền — nhấn Bóc phụ đề để mở lại')
            return
        self.ui.stt_win = None
        self.destroy()
        try:
            self.ui.r.focus_set()
        except Exception:
            pass


def open_manual_stt(ui, target_clip=None):
    """Open or restore singleton 2-Column Manual STT Studio with Panel Reuse (<20ms reopen)
    and zero duplicate jobs while running in background (§03)."""
    import stt_dialog_v2 as SD2
    existing = getattr(ui, 'stt_win', None)
    if existing and existing.winfo_exists():
        if hasattr(existing, 'on_reopen'):
            existing.on_reopen(target_clip=target_clip)
        existing.deiconify()
        existing.lift()
        try:
            existing.focus_force()
        except Exception:
            pass
        return existing
    win = SD2.ManualSTTDialog(ui, target_clip=target_clip)
    ui.stt_win = win
    return win
