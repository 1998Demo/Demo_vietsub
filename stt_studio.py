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

import studio_core as C
from studio_core import L, E, TRACKS, clip

import version_info
MODELS_ROOT = version_info.get_models_root()
STT_CACHE_DIR = Path.home() / '.dm_editor' / 'stt_cache'
STT_PREFS_PATH = Path.home() / '.dm_editor' / 'stt_prefs.json'

_MODEL_CACHE = {}  # (engine_key, model_path, device) -> loaded model instance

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
    'Chỉ bổ sung các đoạn chưa có phụ đề',
    'Thay thế phụ đề trong phạm vi đã chọn',
    'Tạo Track mới để giữ bản cũ',
)

HALLUCINATION_RE = re.compile(
    r'(?i)(amara\.org|subtitles?\s+by|transcribed\s+by|www\.|https?://|订阅|点赞|感谢观看|字幕组|请不吝点赞)'
)
SPECIAL_TOKEN_RE = re.compile(r'<\|[^|]+\|>')


def load_stt_prefs():
    default = {
        'language': 'Tự động phát hiện (Auto)',
        'engine': 'Faster-Whisper (Local)',
        'model': '',
        'device': 'CPU',
        'target_track': 'S1',
        'conflict_mode': CONFLICT_MODES[0],
        'clean_stt': True,
        'protect_manual': True,
        'save_default': False,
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


def discover_models(engine_name, ui=None):
    """Return list of dicts: {label, name, path, backend, status, ready} for the real installed models."""
    out = []
    if engine_name == 'Faster-Whisper (Local)':
        has_pkg = True
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            has_pkg = False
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
    elif engine_name == 'FunASR / SenseVoice (Local)':
        has_pkg = True
        try:
            import funasr  # noqa: F401
        except Exception:
            has_pkg = False
        root = MODELS_ROOT / 'stt_funasr'
        for name, desc in [('funasr-paraformer-zh', 'Paraformer ZH (Tiếng Trung)'), ('funasr-sensevoice', 'SenseVoice Multilingual')]:
            d = root / name
            has_pt = d.is_dir() and any(d.rglob('model.pt'))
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
    return out


def probe_audio_metadata(path):
    """Probe exact media audio streams via ffprobe."""
    p = Path(path)
    if not p.is_file():
        return {'ok': False, 'error': 'Tệp nguồn không tồn tại.', 'streams': []}
    try:
        j = json.loads(L.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(p)], timeout=15))
    except Exception as exc:
        return {'ok': False, 'error': f'Không đọc được metadata tệp: {exc}', 'streams': []}
    a_streams = [s for s in j.get('streams', []) if s.get('codec_type') == 'audio']
    dur_s = float(j.get('format', {}).get('duration') or (a_streams[0].get('duration') if a_streams else 0) or 0)
    fmt = j.get('format', {}).get('format_name', p.suffix.lstrip('.')).split(',')[0].upper()
    if not a_streams:
        return {'ok': False, 'error': 'Video/tệp nguồn không có luồng âm thanh (No Audio Stream).', 'streams': [], 'dur_ms': round(dur_s * 1000), 'format': fmt}
    parsed = []
    for idx, s in enumerate(a_streams):
        parsed.append({
            'index': idx,
            'stream_idx': s.get('index', idx),
            'codec': s.get('codec_name', 'unknown'),
            'sample_rate': int(s.get('sample_rate') or 0),
            'channels': int(s.get('channels') or 0),
            'lang': (s.get('tags') or {}).get('language', ''),
        })
    return {
        'ok': True, 'error': '', 'file': str(p.resolve()), 'name': p.name,
        'dur_ms': round(dur_s * 1000), 'format': fmt, 'streams': parsed,
    }


def clean_stt_cues(raw_cues, enabled=True):
    """Non-destructive Clean STT filter: preserves raw_text, removes artifacts/dup-hallucinations,
    flags low-confidence/suspicious cues as 'review' without deleting meaningful dialogue."""
    cleaned = []
    prev_norm = ''
    for item in raw_cues:
        raw_txt = item.get('text') or ''
        txt = raw_txt.strip()
        status = 'ok'
        reason = ''
        if enabled:
            txt = SPECIAL_TOKEN_RE.sub('', txt)
            txt = re.sub(r'\s+', ' ', txt).strip()
            txt = re.sub(r'([,，.。!！?？])\1{2,}', r'\1', txt)
            if not txt:
                continue
            # Consecutive exact hallucination repeat check
            norm = re.sub(r'[\s\W_]+', '', txt.lower())
            if norm and norm == prev_norm and (item['end_ms'] - item['start_ms']) < 1800:
                status = 'review'
                reason = 'Nghi lặp câu liền kề'
            elif HALLUCINATION_RE.search(txt):
                status = 'review'
                reason = 'Nghi nhiễu / hallucination'
            prev_norm = norm
        if not txt:
            continue
        conf = item.get('confidence')
        if conf is not None and conf < 0.45 and status == 'ok':
            status = 'review'
            reason = f'Độ tin cậy thấp ({int(conf * 100)}%)'
        if (item['end_ms'] - item['start_ms']) < 80:
            status = 'review'
            reason = 'Thời lượng quá ngắn'
        cleaned.append({
            'start_ms': int(item['start_ms']),
            'end_ms': int(item['end_ms']),
            'text': txt,
            'raw_text': raw_txt,
            'confidence': conf,
            'status': status,
            'reason': reason,
        })
    return cleaned


def map_source_to_timeline(src_ms, clip_tl_start, clip_src_offset, speed=1.0):
    """Exact formula (§10): timelineTime = timelineClipStart + (sourceTime - sourceIn) / speed."""
    spd = max(0.25, min(4.0, float(speed or 1.0)))
    return int(round(clip_tl_start + (src_ms - clip_src_offset) / spd))


def _overlap(a1, b1, a2, b2):
    return a1 < b2 and a2 < b1


class STTJobRunner:
    """Executes the real 6-step Manual STT pipeline asynchronously with cancel & session guards."""

    def __init__(self, ui, cfg, on_progress=None, on_done=None, on_error=None):
        self.ui = ui
        self.cfg = dict(cfg)
        self.on_progress = on_progress
        self.on_done = on_done
        self.on_error = on_error
        self.cancel_ev = threading.Event()
        self.running = False
        self.session_file = ui.m.get('file', '')
        self.session_rev = ui.tl_actions.revision if hasattr(ui, 'tl_actions') else 0
        self.job_id = C.uid()
        self.t_start = 0.0

    def cancel(self):
        self.cancel_ev.set()

    def _emit(self, step_idx, pct, stage, log_msg='', count=0):
        if self.on_progress:
            elapsed = time.monotonic() - self.t_start if self.t_start else 0.0
            self.ui.q.put(lambda: self.on_progress(step_idx, pct, stage, log_msg, count, elapsed))

    def start(self):
        self.running = True
        self.t_start = time.monotonic()
        threading.Thread(target=self.run_sync, daemon=True).start()

    def _prepare_segment_wav(self, src_file, stream_idx, src_in_ms, src_dur_ms):
        STT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        st = Path(src_file).stat()
        key = hashlib.sha256(f'{src_file}|{st.st_size}|{st.st_mtime_ns}|{stream_idx}|{src_in_ms}|{src_dur_ms}'.encode()).hexdigest()[:16]
        wav_path = STT_CACHE_DIR / f'stt_{key}.wav'
        if wav_path.is_file() and wav_path.stat().st_size > 200:
            return wav_path, True
        tmp_wav = wav_path.with_suffix('.tmp.wav')
        cmd = C.base() + [
            '-ss', f'{max(0.0, src_in_ms / 1000.0):.3f}',
            '-t', f'{max(0.1, src_dur_ms / 1000.0):.3f}',
            '-i', str(src_file),
            '-map', f'0:a:{int(stream_idx)}',
            '-vn', '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le',
            '-y', str(tmp_wav),
        ]
        L.run(cmd)
        if not tmp_wav.is_file() or tmp_wav.stat().st_size < 100:
            raise ValueError('Không trích xuất được âm thanh 16kHz mono để nhận diện.')
        tmp_wav.replace(wav_path)
        return wav_path, False

    def _run_faster_whisper(self, wav_path, model_path, device, lang_code, audio_dur_s):
        from faster_whisper import WhisperModel
        want_cuda = 'CUDA' in (device or '')
        attempts = [('cuda', 'float16'), ('cuda', 'int8_float16'), ('cpu', 'int8')] if want_cuda else [('cpu', 'int8')]
        lang = None if lang_code == 'auto' else lang_code
        last_err = None

        for dev, ctype in attempts:
            try:
                cache_key = ('fw', model_path, dev, ctype)
                wm = _MODEL_CACHE.get(cache_key)
                if wm is None:
                    self._emit(2, 26, f'02. Đang nạp model ({dev.upper()} / {ctype})…', f'Nạp Faster-Whisper trên {dev.upper()} ({ctype})…', 0)
                    wm = WhisperModel(model_path, device=dev, compute_type=ctype, local_files_only=True)
                    _MODEL_CACHE[cache_key] = wm

                beam = 5 if dev == 'cuda' else 3
                try:
                    segs, info = wm.transcribe(
                        str(wav_path), language=lang, beam_size=beam,
                        word_timestamps=True, vad_filter=True, condition_on_previous_text=False,
                    )
                except Exception as vad_exc:
                    if 'onnx' in str(vad_exc).lower() or 'silero' in str(vad_exc).lower() or 'vad' in str(vad_exc).lower():
                        self._emit(3, 28, '03. Bóc phụ đề (tắt VAD dự phòng)…', f'VAD dự phòng ({vad_exc}); tiếp tục bóc trực tiếp.', 0)
                        segs, info = wm.transcribe(
                            str(wav_path), language=lang, beam_size=beam,
                            word_timestamps=True, vad_filter=False, condition_on_previous_text=False,
                        )
                    else:
                        raise

                detected_lang = getattr(info, 'language', lang or 'auto')
                raw = []
                for sg in segs:
                    if self.cancel_ev.is_set():
                        break
                    txt = (sg.text or '').strip()
                    if not txt:
                        continue
                    avg_lp = getattr(sg, 'avg_logprob', None)
                    conf = round(max(0.0, min(1.0, 2.71828 ** avg_lp)), 3) if avg_lp is not None else None
                    raw.append({
                        'start_ms': round(sg.start * 1000.0),
                        'end_ms': round(sg.end * 1000.0),
                        'text': txt,
                        'confidence': conf,
                    })
                    pct = 25 + int(50 * min(1.0, (sg.end / max(0.2, audio_dur_s))))
                    self._emit(3, pct, f'03. Đang bóc phụ đề ({dev.upper()})…', f'  [{E.stamp(round(sg.start * 1000))}] {txt[:48]}', len(raw))
                return raw, detected_lang
            except Exception as exc:
                last_err = exc
                if dev == 'cuda':
                    self._emit(3, 27, '03. Tự động chuyển sang chế độ ổn định…', f'⚠ CUDA ({ctype}) không khả dụng ({exc}) — chuyển dự phòng tiếp theo…', 0)
                    continue
                raise
        raise RuntimeError(f'Không chạy được Faster-Whisper: {last_err}')

    def _run_funasr(self, wav_path, model_path, device, lang_code):
        from funasr import AutoModel
        dev = 'cuda:0' if 'CUDA' in device else 'cpu'
        cache_key = ('funasr', model_path, dev)
        am = _MODEL_CACHE.get(cache_key)
        if am is None:
            try:
                am = AutoModel(model=model_path, device=dev, disable_update=True)
            except Exception:
                am = AutoModel(model=model_path, device='cpu', disable_update=True)
            _MODEL_CACHE[cache_key] = am
        res = am.generate(input=str(wav_path), language=lang_code if lang_code != 'auto' else 'auto')
        raw = []
        for item in (res if isinstance(res, list) else []):
            txt = (item.get('text') or '').strip()
            if not txt:
                continue
            ts = item.get('timestamp')
            if isinstance(ts, list) and ts and isinstance(ts[0], (list, tuple)):
                a_ms, b_ms = int(ts[0][0]), int(ts[-1][1])
            else:
                a_ms, b_ms = 0, int(self.cfg.get('seg_src_dur_ms', 2000))
            raw.append({'start_ms': a_ms, 'end_ms': max(a_ms + 100, b_ms), 'text': txt, 'confidence': None})
        return raw, (lang_code if lang_code != 'auto' else 'zh')

    def run_sync(self):
        try:
            cfg = self.cfg
            src_file = cfg['source_file']
            # STEP 01: Probe Video/Audio
            self._emit(1, 5, '01. Kiểm tra nguồn Video/Audio…', f'Kiểm tra nguồn: {Path(src_file).name}')
            meta = probe_audio_metadata(src_file)
            if not meta['ok']:
                raise ValueError(meta['error'])
            if self.cancel_ev.is_set():
                return self._finish_cancelled()

            # STEP 02: Prepare Audio & Model
            self._emit(2, 15, '02. Chuẩn bị audio 16kHz & nạp model STT…',
                       f"Chuẩn hóa âm thanh [{E.stamp(cfg['src_in_ms'])} → {E.stamp(cfg['src_in_ms'] + cfg['src_dur_ms'])}]")
            wav_path, from_cache = self._prepare_segment_wav(
                src_file, cfg.get('stream_idx', 0), cfg['src_in_ms'], cfg['src_dur_ms']
            )
            self._emit(2, 24, '02. Chuẩn bị audio & model hoàn tất',
                       'Dùng audio cache 16kHz mono.' if from_cache else 'Đã chuẩn hóa WAV 16kHz mono xong.')
            if self.cancel_ev.is_set():
                return self._finish_cancelled()

            # STEP 03: Speech-to-Text
            self._emit(3, 28, f"03. Đang bóc phụ đề ({cfg['model_name']})…", f"Bắt đầu chạy {cfg['engine']} • {cfg['model_name']}")
            if cfg['engine'] == 'Faster-Whisper (Local)':
                raw_cues, det_lang = self._run_faster_whisper(
                    wav_path, cfg['model_path'], cfg['device'], cfg['lang_code'], cfg['src_dur_ms'] / 1000.0
                )
            elif cfg['engine'] == 'FunASR / SenseVoice (Local)':
                raw_cues, det_lang = self._run_funasr(wav_path, cfg['model_path'], cfg['device'], cfg['lang_code'])
            elif cfg['engine'] == 'Google Gemini Transcribe (Cloud)':
                g_cues = self.ui.gemini.transcribe(wav_path, model_id=cfg['model_name'], lang=cfg['lang_code'], verbatim=True)
                raw_cues = [
                    {'start_ms': int(x.get('start_ms', 0)), 'end_ms': int(x.get('end_ms', 0)),
                     'text': x.get('text', ''), 'confidence': x.get('confidence')}
                    for x in g_cues if int(x.get('end_ms', 0)) > int(x.get('start_ms', 0))
                ]
                det_lang = cfg['lang_code']
            else:
                raise ValueError('OpenAI Speech-to-Text cần kết nối API hợp lệ và không chạy tự động trong chế độ cục bộ.')

            if self.cancel_ev.is_set():
                return self._finish_cancelled()

            # STEP 04: Clean STT
            self._emit(4, 80, '04. Clean STT & kiểm tra câu nhận diện…', f'Nhận diện thô {len(raw_cues)} câu, đang làm sạch…', len(raw_cues))
            cleaned = clean_stt_cues(raw_cues, enabled=bool(cfg.get('clean_stt', True)))

            # STEP 05: Timecode Alignment & Validation
            self._emit(5, 88, '05. Căn chỉnh Timestamp & kiểm tra dữ liệu…', f'Ánh xạ {len(cleaned)} câu về hệ tọa độ Timeline…', len(cleaned))
            clip_tl_a = int(cfg['tl_start_ms'])
            clip_tl_b = int(cfg['tl_end_ms'])
            src_in_ms = int(cfg['src_in_ms'])
            spd = max(0.25, min(4.0, float(cfg.get('speed', 1.0))))
            aligned = []
            for item in cleaned:
                abs_src_a = src_in_ms + item['start_ms']
                abs_src_b = src_in_ms + item['end_ms']
                tl_a = max(clip_tl_a, map_source_to_timeline(abs_src_a, clip_tl_a, src_in_ms, spd))
                tl_b = min(clip_tl_b, map_source_to_timeline(abs_src_b, clip_tl_a, src_in_ms, spd))
                if tl_b <= tl_a:
                    tl_b = min(clip_tl_b, tl_a + 120)
                if tl_b <= tl_a:
                    continue
                aligned.append({
                    'tl_a': tl_a, 'tl_b': tl_b,
                    'src_a': abs_src_a, 'src_b': abs_src_b,
                    'text': item['text'], 'raw_text': item['raw_text'],
                    'confidence': item['confidence'], 'status': item['status'], 'reason': item['reason'],
                })

            # STEP 06: Commit to Timeline on UI thread (with session & lock guard!)
            self._emit(6, 94, '06. Đang ghi phụ đề vào Track Timeline…', f'Ghi {len(aligned)} câu vào track {cfg["target_track"]}…', len(aligned))
            elapsed = time.monotonic() - self.t_start
            payload = {
                'aligned': aligned, 'detected_lang': det_lang, 'elapsed': elapsed,
                'source_name': Path(src_file).name, 'model_name': cfg['model_name'],
                'target_track': cfg['target_track'], 'tl_a': clip_tl_a, 'tl_b': clip_tl_b,
                'source_clip_id': cfg.get('source_clip_id', ''), 'conflict_mode': cfg.get('conflict_mode', CONFLICT_MODES[0]),
                'protect_manual': bool(cfg.get('protect_manual', True)),
            }

            def commit_on_ui():
                try:
                    report = self._commit_to_timeline(payload)
                    self.running = False
                    if self.on_done:
                        self.on_done(report)
                except Exception as exc:
                    self.running = False
                    if self.on_error:
                        self.on_error(str(exc))

            self.ui.q.put(commit_on_ui)
        except Exception as exc:
            self.running = False
            msg = str(exc)
            if self.on_error:
                self.ui.q.put(lambda m=msg: self.on_error(m))

    def _finish_cancelled(self):
        self.running = False
        if self.on_error:
            self.ui.q.put(lambda: self.on_error('__CANCELLED__'))

    def _commit_to_timeline(self, payload):
        ui = self.ui
        m = ui.m
        # Session & clip guard (§18)
        if self.session_file and m.get('file', '') != self.session_file:
            raise ValueError('Video trong phiên đã thay đổi trong lúc chạy STT — đã hủy ghi để bảo vệ dữ liệu.')
        src_cid = payload['source_clip_id']
        if src_cid and not any(c['id'] == src_cid for c in m.get('clips', [])):
            raise ValueError('Clip nguồn đã bị xóa khỏi Timeline — đã hủy ghi kết quả cũ.')

        target_track = payload['target_track']
        if payload['conflict_mode'] == CONFLICT_MODES[2]:
            # Choose an empty subtitle track if available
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
        replace_mode = (payload['conflict_mode'] == CONFLICT_MODES[1])

        ui.mark()  # Single atomic Undo step!
        if replace_mode:
            for c in list(m['clips']):
                if c['k'] != target_track:
                    continue
                if protect_manual and c.get('manual'):
                    continue
                if _overlap(c['a'], c['b'], tl_a, tl_b):
                    m['clips'].remove(c)

        added = 0
        review_cnt = 0
        skipped = 0
        for row in aligned:
            existing_hit = any(
                c['k'] == target_track and _overlap(c['a'], c['b'], row['tl_a'], row['tl_b'])
                and (c.get('manual') if protect_manual else (not replace_mode))
                for c in m['clips']
            )
            if existing_hit:
                skipped += 1
                continue
            nc = clip(
                target_track, row['tl_a'], row['tl_b'], row['text'],
                raw_text=row['raw_text'],
                source_clip_id=src_cid,
                source_start=row['src_a'],
                source_end=row['src_b'],
                confidence=row['confidence'],
                stt_status=row['status'],
                stt_reason=row['reason'],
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
        if hasattr(ui, 'tl_actions'):
            ui.tl_actions.bump_revision()
        # Preserve Playhead & zoom, show result immediately on Timeline & Preview!
        ui.update()
        ui.status(f'✓ Đã ghi {added} câu phụ đề vào Track {target_track}')

        return {
            'source': payload['source_name'],
            'model': payload['model_name'],
            'language': payload['detected_lang'],
            'track': target_track,
            'total': len(aligned),
            'added': added,
            'review': review_cnt,
            'skipped': skipped,
            'errors': 0,
            'elapsed': payload['elapsed'],
        }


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
    """Open or restore singleton 2-Column Manual STT Studio without resetting an active background job."""
    import stt_dialog_v2 as SD2
    existing = getattr(ui, 'stt_win', None)
    if existing and existing.winfo_exists():
        existing.deiconify()
        existing.lift()
        existing.focus_force()
        return existing
    win = SD2.ManualSTTDialog(ui, target_clip=target_clip)
    ui.stt_win = win
    return win
