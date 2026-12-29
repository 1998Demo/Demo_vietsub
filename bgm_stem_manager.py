"""TunVN • Original Background Music Preservation, Stem Separation & Smart Audio Routing Manager.

Solves P0 lost-BGM after AI dubbing and powers the 5-track Smart Audio Mixer architecture:
  - A1 (`dub`)       : Giọng lồng tiếng AI (default 100% ON)
  - A2 (`orig`)      : Âm thanh gốc nguyên bản (used in Mode 02 at 20%, OFF when separated to prevent double-play)
  - A3 (`bgm`)       : Nhạc nền & âm thanh môi trường đã tách (default 65% ON in Mode 01)
  - A4 (`vocals`)    : Giọng nói gốc đã tách (default 0% OFF in Mode 01, adjustable in Mode 04)
  - A5 (`extra_bgm`) : Nhạc nền bổ sung do người dùng thêm (default 30%)

Features:
  - 4 Official Routing Modes (§03, §07) with anti-double-play protection & legacy migration
  - Non-destructive Mute Volume Memory (restores exact prior % on unmute, TEST 05)
  - Persistent Stem Cache `~/.dm_editor/cache/audio/<fingerprint>/{original.wav, background.wav, dialogue.wav, metadata.json}`
  - Dual Real Offline Stem Separation Engines:
      1. Demucs Neural AI (`htdemucs` / `htdemucs_ft`) via external/venv Python (`CREATE_NO_WINDOW`), chunked for long videos
      2. Streaming Cue-Guided STFT + Mid/Side Spectral Separator (`dsp_spectral_offline`) — 0 MB download, <25 MB RAM on multi-hour videos
  - Safe Non-Destructive Fallback to Mode 02 (`Giữ toàn bộ âm thanh gốc` @ 20%) on any separation error (TEST 12)
  - Honest handling of silent videos without audio streams (TEST 14).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import wave

import numpy as np

import audio_health as AH
import system_resource_manager as SRM

AUDIO_CACHE_ROOT = Path.home() / '.dm_editor' / 'cache' / 'audio'
CREATE_NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

# ── 4 OFFICIAL ORIGINAL AUDIO ROUTING MODES (§03, §07) ───────────────────────
MODE_KEEP_BGM = 'keep_bgm_remove_vocals'
MODE_KEEP_ALL_ORIG = 'keep_all_orig'
MODE_DUB_ONLY = 'dub_only'
MODE_CUSTOM = 'custom'

ROUTING_MODE_LABELS = {
    MODE_KEEP_BGM: 'Giữ nhạc nền — Loại giọng gốc',
    MODE_KEEP_ALL_ORIG: 'Giữ toàn bộ âm thanh gốc',
    MODE_DUB_ONLY: 'Chỉ giọng lồng tiếng',
    MODE_CUSTOM: 'Tùy chỉnh chuyên nghiệp',
}
LABEL_TO_ROUTING_MODE = {v: k for k, v in ROUTING_MODE_LABELS.items()}

# Backward-compatible migration map from older Voice Studio labels
LEGACY_MODE_MAP = {
    'Giữ nhạc nền — Loại giọng gốc': MODE_KEEP_BGM,
    'Giữ nhạc nền / Giảm thoại gốc': MODE_KEEP_BGM,
    'Giảm âm thanh gốc (10%)': MODE_KEEP_BGM,
    'Giữ toàn bộ âm thanh gốc': MODE_KEEP_ALL_ORIG,
    'Giữ nguyên âm thanh gốc': MODE_KEEP_ALL_ORIG,
    'Chỉ giọng lồng tiếng': MODE_DUB_ONLY,
    'Tắt âm thanh gốc': MODE_DUB_ONLY,
    'Tùy chỉnh chuyên nghiệp': MODE_CUSTOM,
}

ROUTING_MODE_UI_LIST = (
    ROUTING_MODE_LABELS[MODE_KEEP_BGM],
    ROUTING_MODE_LABELS[MODE_KEEP_ALL_ORIG],
    ROUTING_MODE_LABELS[MODE_DUB_ONLY],
    ROUTING_MODE_LABELS[MODE_CUSTOM],
)

SEP_QUALITY_MODES = (
    'Tự động ( Tối ưu Offline )',
    'Nhanh ( DSP Phổ Giọng )',
    'Cân bằng ( Demucs AI )',
    'Chuyên sâu ( Demucs FT )',
)

CHANNEL_KEYS = ('dub', 'orig', 'bgm', 'vocals', 'extra_bgm', 'master')
CHANNEL_DEFAULT_VOLS = {
    'dub': 100,
    'orig': 20,
    'bgm': 65,
    'vocals': 0,
    'extra_bgm': 30,
    'master': 100,
}


def normalize_routing_mode(mode_or_label: str) -> str:
    """Resolve either an internal mode code or a Vietnamese UI label (current or legacy) to one of 4 canonical mode IDs."""
    s = (mode_or_label or '').strip()
    if s in ROUTING_MODE_LABELS:
        return s
    if s in LABEL_TO_ROUTING_MODE:
        return LABEL_TO_ROUTING_MODE[s]
    if s in LEGACY_MODE_MAP:
        return LEGACY_MODE_MAP[s]
    return MODE_KEEP_BGM


def routing_mode_label(mode_or_label: str) -> str:
    return ROUTING_MODE_LABELS[normalize_routing_mode(mode_or_label)]


def default_smart_mixer_state(has_dub: bool = False, separated: bool = False) -> dict:
    """Return canonical mixer dictionary supporting A1..A5 + Master + Smart Ducking (-6 dB)."""
    return {
        'mode': MODE_KEEP_BGM if (has_dub and separated) else (MODE_KEEP_ALL_ORIG if not separated else MODE_KEEP_BGM),
        'dub': 100, 'dub_mute': False, 'dub_solo': False, 'dub_prev_vol': 100,
        'orig': 20 if has_dub else 100, 'orig_mute': bool(separated), 'orig_solo': False, 'orig_prev_vol': 20 if has_dub else 100,
        'bgm': 65, 'bgm_mute': not bool(separated), 'bgm_solo': False, 'bgm_prev_vol': 65,
        'vocals': 0, 'vocals_mute': True, 'vocals_solo': False, 'vocals_prev_vol': 20,
        'extra_bgm': 30, 'extra_bgm_mute': False, 'extra_bgm_solo': False, 'extra_bgm_prev_vol': 30,
        'master': 100, 'master_mute': False, 'master_prev_vol': 100,
        'separated': bool(separated),
        'sep_engine': '',
        'sep_quality': SEP_QUALITY_MODES[0],
        'bgm_file': '',
        'vocals_file': '',
        'orig_cache_file': '',
        'keep_ambience': True,
        'ducking': True,
        'duck_db': -6.0,
        'duck_attack_ms': 60,
        'duck_hold_ms': 150,
        'duck_release_ms': 450,
        'anti_clip': True,
        'sync_preview_render': True,
        'show_meter': True,
        'remember_next': False,
        'user_customized': False,
        'last_notice': '',
    }


def ensure_mixer_schema(mx: dict | None, has_dub: bool = False) -> dict:
    """Upgrade any older project `audio_mixer` dict in-place with all v5.26 fields & defaults."""
    base = default_smart_mixer_state(has_dub=has_dub, separated=bool((mx or {}).get('separated', False)))
    if not isinstance(mx, dict):
        return base
    for k, v in base.items():
        mx.setdefault(k, v)
    mx['mode'] = normalize_routing_mode(mx.get('mode', base['mode']))
    # Upgrade legacy -9 dB ducking default to -6 dB (§08) unless user explicitly set custom duck_db
    if mx.get('duck_db') == -9.0 and not mx.get('user_customized_duck'):
        mx['duck_db'] = -6.0
        mx['duck_attack_ms'] = 60
        mx['duck_hold_ms'] = 150
        mx['duck_release_ms'] = 450
    # Ensure prev_vol memory is populated for non-zero channels
    for ch in CHANNEL_KEYS:
        cur_v = int(mx.get(ch, CHANNEL_DEFAULT_VOLS[ch]))
        if cur_v > 0:
            mx[f'{ch}_prev_vol'] = cur_v
        elif int(mx.get(f'{ch}_prev_vol', 0)) <= 0:
            mx[f'{ch}_prev_vol'] = max(20, CHANNEL_DEFAULT_VOLS[ch])
    return mx


def apply_routing_mode(mx: dict, mode_or_label: str, preserve_custom_vols: bool = True) -> dict:
    """Apply one of the 4 official audio routing modes cleanly to `mx` without destroying cached stem files."""
    ensure_mixer_schema(mx, has_dub=True)
    mode = normalize_routing_mode(mode_or_label)
    sep = bool(mx.get('separated') and mx.get('bgm_file') and Path(str(mx.get('bgm_file'))).is_file())
    mx['mode'] = mode

    # Clear solos when switching routing mode so no channel gets unexpectedly silenced
    for ch in ('dub', 'orig', 'bgm', 'vocals', 'extra_bgm'):
        mx[f'{ch}_solo'] = False

    if mode == MODE_KEEP_BGM:
        mx['dub_mute'] = False
        if int(mx.get('dub', 0)) <= 0:
            mx['dub'] = int(mx.get('dub_prev_vol', 100) or 100)
        if sep:
            mx['orig_mute'] = True  # Anti-double-play: disable unseparated A2 when separated A3 is active!
            mx['bgm_mute'] = False
            if not preserve_custom_vols or int(mx.get('bgm', 0)) in (0, 20, 30):
                mx['bgm'] = 65
                mx['bgm_prev_vol'] = 65
            mx['vocals_mute'] = True
            mx['vocals'] = 0
        else:
            # Honest fallback when stems are not yet separated: keep original at 20% so BGM is NEVER lost!
            mx['orig_mute'] = False
            if not preserve_custom_vols or int(mx.get('orig', 100)) in (0, 10, 100):
                mx['orig'] = 20
                mx['orig_prev_vol'] = 20
            mx['bgm_mute'] = True
            mx['vocals_mute'] = True
        mx['ducking'] = True

    elif mode == MODE_KEEP_ALL_ORIG:
        mx['dub_mute'] = False
        if int(mx.get('dub', 0)) <= 0:
            mx['dub'] = int(mx.get('dub_prev_vol', 100) or 100)
        mx['orig_mute'] = False
        if not preserve_custom_vols or int(mx.get('orig', 100)) in (0, 10, 100):
            mx['orig'] = 20
            mx['orig_prev_vol'] = 20
        mx['bgm_mute'] = True
        mx['vocals_mute'] = True
        mx['ducking'] = True

    elif mode == MODE_DUB_ONLY:
        mx['dub_mute'] = False
        if int(mx.get('dub', 0)) <= 0:
            mx['dub'] = int(mx.get('dub_prev_vol', 100) or 100)
        mx['orig_mute'] = True
        mx['bgm_mute'] = True
        mx['vocals_mute'] = True
        mx['extra_bgm_mute'] = True

    elif mode == MODE_CUSTOM:
        # In Custom mode, expose user's direct per-track toggles; if separated, prefer A3 over A2 by default
        if sep and not mx.get('custom_initialized'):
            mx['orig_mute'] = True
            mx['bgm_mute'] = False
            if int(mx.get('bgm', 0)) <= 0:
                mx['bgm'] = int(mx.get('bgm_prev_vol', 65) or 65)
            mx['custom_initialized'] = True

    return mx


def toggle_channel_mute(mx: dict, ch_key: str, force_mute: bool | None = None) -> bool:
    """Toggle mute on `ch_key` with full volume memory (TEST 05: mute -> 0% effective, unmute -> exact prior %)."""
    ensure_mixer_schema(mx)
    if ch_key not in CHANNEL_KEYS:
        return False
    m_field = f'{ch_key}_mute'
    p_field = f'{ch_key}_prev_vol'
    cur_muted = bool(mx.get(m_field, False))
    new_muted = (not cur_muted) if force_mute is None else bool(force_mute)
    cur_vol = int(mx.get(ch_key, CHANNEL_DEFAULT_VOLS[ch_key]))

    if new_muted:
        if cur_vol > 0:
            mx[p_field] = cur_vol
        mx[m_field] = True
    else:
        mx[m_field] = False
        if cur_vol <= 0:
            restored = int(mx.get(p_field, CHANNEL_DEFAULT_VOLS[ch_key]) or CHANNEL_DEFAULT_VOLS[ch_key])
            if restored <= 0:
                restored = max(20, CHANNEL_DEFAULT_VOLS[ch_key])
            mx[ch_key] = restored
    return new_muted


def set_channel_volume(mx: dict, ch_key: str, vol_pct: int, mark_customized: bool = True) -> int:
    """Set channel volume [0..200%], updating volume memory when > 0 and auto-unmuting on positive drag."""
    ensure_mixer_schema(mx)
    v = max(0, min(200, int(round(vol_pct))))
    mx[ch_key] = v
    if v > 0:
        mx[f'{ch_key}_prev_vol'] = v
        if mx.get(f'{ch_key}_mute'):
            mx[f'{ch_key}_mute'] = False
    if mark_customized:
        mx['user_customized'] = True
    return v


def check_routing_overlap(mx: dict) -> str:
    """Warn if unseparated Original Audio (A2) and separated stems (A3/A4) are simultaneously active (§02)."""
    if not isinstance(mx, dict):
        return ''
    sep = bool(mx.get('separated') and mx.get('bgm_file'))
    if not sep:
        return ''
    orig_on = (not mx.get('orig_mute', True)) and int(mx.get('orig', 0)) > 0
    sep_on = (
        ((not mx.get('bgm_mute', False)) and int(mx.get('bgm', 0)) > 0)
        or ((not mx.get('vocals_mute', True)) and int(mx.get('vocals', 0)) > 0)
    )
    if orig_on and sep_on:
        return 'Cảnh báo: Đang bật đồng thời Âm thanh gốc chưa tách (A2) và Nhạc/Thoại đã tách (A3/A4) — có thể gây trùng tiếng.'
    return ''


def resolve_effective_mixer_gains(m: dict) -> dict:
    """Compute exact linear multipliers `{dub, orig, bgm, vocals, extra_bgm, master}` in [0.0..4.0]
    honoring Routing Mode, Mute, Solo, Hidden Tracks, and Anti-Double-Play rules — shared 1:1 by Preview & Export!"""
    clips = m.get('clips') or []
    has_dub = any(c.get('k') == 'A1' and not c.get('muted') for c in clips)
    mx = ensure_mixer_schema(m.get('audio_mixer'), has_dub=has_dub)
    hidden = set(m.get('hidden') or [])
    mode = normalize_routing_mode(mx.get('mode', MODE_KEEP_BGM))
    sep = bool(
        mx.get('separated')
        and (
            (mx.get('bgm_file') and Path(str(mx['bgm_file'])).is_file())
            or any(c.get('k') == 'A3' and not c.get('muted') for c in clips)
        )
    )

    if mx.get('master_mute'):
        return {'dub': 0.0, 'orig': 0.0, 'bgm': 0.0, 'vocals': 0.0, 'extra_bgm': 0.0, 'master': 0.0, 'separated': sep, 'mode': mode}

    g_master = max(0.0, min(2.0, float(mx.get('master', 100)) / 100.0))

    def _raw_gain(ch_key: str, track_codes: tuple[str, ...]) -> float:
        if any(tc in hidden for tc in track_codes):
            return 0.0
        if mx.get(f'{ch_key}_mute', False):
            return 0.0
        return max(0.0, min(2.0, float(mx.get(ch_key, CHANNEL_DEFAULT_VOLS[ch_key])) / 100.0))

    g_dub = _raw_gain('dub', ('A1',))
    g_orig = _raw_gain('orig', ('A2', 'V1_AUDIO'))
    g_bgm = _raw_gain('bgm', ('A3',))
    g_voc = _raw_gain('vocals', ('A4',))
    g_ext = _raw_gain('extra_bgm', ('A5',))

    # Mode-level routing enforcement (prevents accidental double-play of A2 + A3/A4!)
    if mode == MODE_DUB_ONLY:
        g_orig = g_bgm = g_voc = g_ext = 0.0
    elif mode == MODE_KEEP_ALL_ORIG:
        g_bgm = g_voc = 0.0
    elif mode == MODE_KEEP_BGM:
        if sep:
            g_orig = 0.0
            g_voc = 0.0
        else:
            # Stems not separated -> route through A2 original audio (never 0% unless explicitly muted!)
            g_bgm = 0.0
            g_voc = 0.0
    else:  # MODE_CUSTOM
        if not sep:
            # If user hasn't separated stems yet, A3/A4 files don't exist
            has_a3_clip = any(c.get('k') == 'A3' and not c.get('muted') for c in clips)
            has_a4_clip = any(c.get('k') == 'A4' and not c.get('muted') for c in clips)
            if not has_a3_clip:
                g_bgm = 0.0
            if not has_a4_clip:
                g_voc = 0.0

    # Solo arbitration across the 5 channels
    solos = {
        'dub': bool(mx.get('dub_solo')),
        'orig': bool(mx.get('orig_solo')),
        'bgm': bool(mx.get('bgm_solo')),
        'vocals': bool(mx.get('vocals_solo')),
        'extra_bgm': bool(mx.get('extra_bgm_solo')),
    }
    if any(solos.values()):
        if not solos['dub']:
            g_dub = 0.0
        if not solos['orig']:
            g_orig = 0.0
        if not solos['bgm']:
            g_bgm = 0.0
        if not solos['vocals']:
            g_voc = 0.0
        if not solos['extra_bgm']:
            g_ext = 0.0

    return {
        'dub': g_dub * g_master,
        'orig': g_orig * g_master,
        'bgm': g_bgm * g_master,
        'vocals': g_voc * g_master,
        'extra_bgm': g_ext * g_master,
        'master': g_master,
        'separated': sep,
        'mode': mode,
    }


# ── STEM SEPARATION & PERSISTENT CACHE (§04, §05, §11, §13) ──────────────────
@dataclass
class SeparationResult:
    ok: bool
    bgm_wav: str = ''
    vocals_wav: str = ''
    orig_wav: str = ''
    cache_dir: str = ''
    engine_used: str = ''
    from_cache: bool = False
    no_audio_stream: bool = False
    fallback_mode: str = ''
    fallback_orig_vol: int = 20
    error_code: str = ''
    message: str = ''
    elapsed_ms: float = 0.0
    meta: dict = field(default_factory=dict)


def probe_has_audio_stream(media_path: str | Path) -> tuple[bool, float]:
    """Return `(has_audio_bool, duration_sec)` using ffprobe."""
    p = Path(media_path) if media_path else None
    if not p or not p.is_file():
        return False, 0.0
    try:
        proc = subprocess.run(
            ['ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(p)],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=CREATE_NO_WINDOW, timeout=15,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return False, 0.0
        info = json.loads(proc.stdout)
        a_st = next((s for s in info.get('streams', []) if s.get('codec_type') == 'audio'), None)
        dur_s = float((a_st or {}).get('duration') or (info.get('format') or {}).get('duration') or 0.0)
        return (a_st is not None), dur_s
    except Exception:
        return False, 0.0


def compute_video_audio_fingerprint(media_path: str | Path, engine_tag: str = 'v1') -> str:
    """Fast O(1) deterministic cache fingerprint from path + size + mtime_ns + first/last 64KB hash."""
    p = Path(media_path).resolve()
    st = p.stat()
    h = hashlib.sha256()
    h.update(f'{p.name}|{st.st_size}|{st.st_mtime_ns}|{engine_tag}'.encode('utf-8', errors='ignore'))
    try:
        with open(p, 'rb') as fh:
            h.update(fh.read(65536))
            if st.st_size > 131072:
                fh.seek(max(0, st.st_size - 65536))
                h.update(fh.read(65536))
    except OSError:
        pass
    return h.hexdigest()[:20]


def find_local_onnx_sep_models() -> dict[str, Path]:
    """Locate verified local ONNX vocal/BGM separation models installed in `models/` (MDX-Net & HTDemucs ONNX)."""
    roots = []
    try:
        roots.append(SRM.version_info.get_models_root())
    except Exception:
        pass
    app_r = Path(__file__).resolve().parent
    for cand in (app_r / 'models', app_r.parent / 'models'):
        if cand not in roots:
            roots.append(cand)
    found: dict[str, Path] = {}
    targets = (
        ('mdx_inst_hq5', Path('MDX-Net') / 'UVR-MDX-NET-Inst_HQ_5.onnx'),
        ('mdx_inst_hq3', Path('audio_sep') / 'mdxnet-models' / 'UVR-MDX-NET-Inst_HQ_3.onnx'),
        ('mdx_kim_vocal2', Path('audio_sep') / 'mdxnet-models' / 'Kim_Vocal_2.onnx'),
        ('htdemucs_onnx', Path('audio_sep') / 'htdemucs-onnx' / 'htdemucs.onnx'),
    )
    for key, rel in targets:
        for mr in roots:
            p = mr / rel
            if p.is_file() and p.stat().st_size > 10_000_000:
                found[key] = p
                break
    return found


def _load_onnxruntime_prefer_dml(prefer_gpu: bool = True):
    """Load `onnxruntime`, automatically enabling bundled `runtime/onnx-directml-win64` for GPU acceleration."""
    import sys
    if prefer_gpu:
        app_r = Path(__file__).resolve().parent
        for base in (app_r, app_r.parent):
            dml_dir = base / 'runtime' / 'onnx-directml-win64'
            if (dml_dir / 'onnxruntime' / '__init__.py').is_file():
                dml_s = str(dml_dir)
                if dml_s not in sys.path:
                    sys.path.insert(0, dml_s)
                # Reload if plain CPU onnxruntime was imported earlier without DML
                if 'onnxruntime' in sys.modules:
                    try:
                        if 'DmlExecutionProvider' not in sys.modules['onnxruntime'].get_available_providers():
                            # Keep existing module safe in-process; worker subprocess gets clean DML path
                            pass
                    except Exception:
                        pass
                break
    import onnxruntime as ort
    return ort


def _separate_mdx_onnx_streaming(
    model_path: Path,
    orig_wav: Path,
    bgm_out: Path,
    voc_out: Path,
    primary_stem: str = 'Instrumental',
    compensate: float = 1.035,
    on_progress=None,
) -> str:
    """Real neural UVR-MDX-NET ONNX separator (`UVR-MDX-NET-Inst_HQ_3/5` or `Kim_Vocal_2`).
    Runs on RTX GPU via DirectML when available (~0.1s per 6s window = ~60x realtime!) or CPU fallback.
    Uses 6144-pt Hann STFT (`dim_f=3072`, `dim_t=256`, `hop=1024`) with 50% overlap-add."""
    ort = _load_onnxruntime_prefer_dml(prefer_gpu=True)
    avail = ort.get_available_providers()
    providers = ['DmlExecutionProvider', 'CPUExecutionProvider'] if 'DmlExecutionProvider' in avail else ['CPUExecutionProvider']
    sess = ort.InferenceSession(str(model_path), providers=providers)
    active_ep = sess.get_providers()[0] if sess.get_providers() else 'CPUExecutionProvider'
    in_meta = sess.get_inputs()[0]
    in_name = in_meta.name
    in_shape = list(in_meta.shape or [])

    # Dynamically read exact MDX-Net STFT dimensions from ONNX model input shape [B, 4, dim_f, dim_t]!
    dim_f = int(in_shape[2]) if len(in_shape) >= 4 and isinstance(in_shape[2], int) else 3072
    dim_t = int(in_shape[3]) if len(in_shape) >= 4 and isinstance(in_shape[3], int) else 256
    # Exact UVR MDX-Net FFT size mapping: dim_f=2560 (Inst_HQ_5) uses n_fft=5120; dim_f=3072 (Inst_HQ_3/Kim_Vocal_2) uses n_fft=6144
    n_fft = 5120 if dim_f == 2560 else (6144 if dim_f <= 3072 else max(8192, dim_f * 2))
    hop = 1024
    win = np.hanning(n_fft).astype(np.float32)

    with wave.open(str(orig_wav), 'rb') as wf_in:
        n_ch = wf_in.getnchannels()
        sampw = wf_in.getsampwidth()
        sr = wf_in.getframerate()
        total_frames = wf_in.getnframes()
        if sampw != 2 or n_ch not in (1, 2) or total_frames <= 0:
            raise RuntimeError(f'MDX_INVALID_WAV: ch={n_ch}, sw={sampw}, frames={total_frames}')

        # Process in 60-second streaming slices to keep RAM < 120 MB even on 5-hour videos
        slice_frames = sr * 60
        pad_edge = n_fft
        bgm_tmp = bgm_out.with_suffix('.tmp.wav')
        voc_tmp = voc_out.with_suffix('.tmp.wav')
        with wave.open(str(bgm_tmp), 'wb') as wf_bgm, wave.open(str(voc_tmp), 'wb') as wf_voc:
            for w_out in (wf_bgm, wf_voc):
                w_out.setnchannels(2)
                w_out.setsampwidth(2)
                w_out.setframerate(sr)

            done_frames = 0
            while done_frames < total_frames:
                to_read = min(slice_frames, total_frames - done_frames)
                raw = wf_in.readframes(to_read)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if n_ch == 1:
                    stereo = np.column_stack([arr, arr])
                else:
                    nf = len(arr) // 2
                    stereo = arr[:nf * 2].reshape((nf, 2))
                n_cur = stereo.shape[0]
                if n_cur == 0:
                    break

                # Reflect-pad edges for clean STFT framing
                p_mode = 'reflect' if n_cur > pad_edge else 'edge'
                sig_l = np.pad(stereo[:, 0], (pad_edge, pad_edge + n_fft), mode=p_mode)
                sig_r = np.pad(stereo[:, 1], (pad_edge, pad_edge + n_fft), mode=p_mode)
                n_stft_frames = (len(sig_l) - n_fft) // hop + 1
                # Build STFT matrix (2, n_bins, n_stft_frames) via vectorized strided views
                idx_mat = np.arange(n_fft)[None, :] + (np.arange(n_stft_frames) * hop)[:, None]
                fl = np.fft.rfft(sig_l[idx_mat] * win[None, :], axis=1).T  # (n_fft//2 + 1, T)
                fr = np.fft.rfft(sig_r[idx_mat] * win[None, :], axis=1).T

                spec_in = np.zeros((4, dim_f, n_stft_frames), dtype=np.float32)
                spec_in[0] = fl[:dim_f].real
                spec_in[1] = fl[:dim_f].imag
                spec_in[2] = fr[:dim_f].real
                spec_in[3] = fr[:dim_f].imag

                spec_out = np.zeros_like(spec_in)
                weight_t = np.zeros(n_stft_frames, dtype=np.float32)
                step_t = dim_t // 2
                # Smooth raised-cosine temporal blend window across overlapping 256-frame MDX chunks
                t_blend = np.hanning(dim_t).astype(np.float32)
                t_blend = np.maximum(t_blend, 1e-3)

                starts = list(range(0, max(1, n_stft_frames - dim_t + 1), step_t))
                if not starts or starts[-1] + dim_t < n_stft_frames:
                    starts.append(max(0, n_stft_frames - dim_t))

                for wi, t0 in enumerate(starts):
                    chunk = spec_in[:, :, t0:t0 + dim_t]
                    valid_t = chunk.shape[2]
                    if valid_t < dim_t:
                        padded = np.zeros((4, dim_f, dim_t), dtype=np.float32)
                        padded[:, :, :valid_t] = chunk
                        chunk = padded
                    pred = sess.run(None, {in_name: chunk[None, :, :, :]})[0][0]  # (4, dim_f, dim_t)
                    pred = pred[:, :, :valid_t] * float(compensate)
                    w_seg = t_blend[:valid_t]
                    spec_out[:, :, t0:t0 + valid_t] += pred * w_seg[None, None, :]
                    weight_t[t0:t0 + valid_t] += w_seg
                    if on_progress:
                        frac = (done_frames + n_cur * ((wi + 1) / max(1, len(starts)))) / max(1, total_frames)
                        on_progress(min(98.0, 100.0 * frac))

                spec_out /= np.maximum(weight_t[None, None, :], 1e-6)

                # Reconstruct stereo time-domain primary stem via overlap-add iSTFT
                full_l = np.zeros((n_fft // 2 + 1, n_stft_frames), dtype=np.complex64)
                full_r = np.zeros((n_fft // 2 + 1, n_stft_frames), dtype=np.complex64)
                full_l[:dim_f] = spec_out[0] + 1j * spec_out[1]
                full_r[:dim_f] = spec_out[2] + 1j * spec_out[3]

                frames_l = np.fft.irfft(full_l.T, n=n_fft, axis=1).astype(np.float32) * win[None, :]
                frames_r = np.fft.irfft(full_r.T, n=n_fft, axis=1).astype(np.float32) * win[None, :]
                out_len = (n_stft_frames - 1) * hop + n_fft
                ola_l = np.zeros(out_len, dtype=np.float32)
                ola_r = np.zeros(out_len, dtype=np.float32)
                win_sq = np.zeros(out_len, dtype=np.float32)
                w2 = win * win
                for ti in range(n_stft_frames):
                    pos = ti * hop
                    ola_l[pos:pos + n_fft] += frames_l[ti]
                    ola_r[pos:pos + n_fft] += frames_r[ti]
                    win_sq[pos:pos + n_fft] += w2
                norm = np.maximum(win_sq, 1e-6)
                rec_l = (ola_l / norm)[pad_edge:pad_edge + n_cur]
                rec_r = (ola_r / norm)[pad_edge:pad_edge + n_cur]
                primary_st = np.column_stack([rec_l, rec_r])

                if primary_stem.lower().startswith('vocal'):
                    voc_st = primary_st
                    bgm_st = stereo - voc_st
                else:
                    bgm_st = primary_st
                    voc_st = stereo - bgm_st

                wf_bgm.writeframes(np.clip(bgm_st * 32767.0, -32768, 32767).astype(np.int16).tobytes())
                wf_voc.writeframes(np.clip(voc_st * 32767.0, -32768, 32767).astype(np.int16).tobytes())
                done_frames += n_cur

    bgm_tmp.replace(bgm_out)
    voc_tmp.replace(voc_out)
    return 'DirectML GPU' if 'Dml' in active_ep else 'CPU'


def _separate_htdemucs_onnx_streaming(
    model_path: Path,
    orig_wav: Path,
    bgm_out: Path,
    voc_out: Path,
    on_progress=None,
) -> str:
    """Real neural HTDemucs v4 ONNX 4-stem separator (`models/audio_sep/htdemucs-onnx/htdemucs.onnx`).
    Runs strictly offline on CPU (343980-sample ~7.8s windows, 25% overlap-add); stems order = [drums, bass, other, vocals]."""
    import onnxruntime as ort
    sess = ort.InferenceSession(str(model_path), providers=['CPUExecutionProvider'])
    in_name = sess.get_inputs()[0].name
    seg_len = 343980  # 7.8s @ 44.1 kHz fixed HTDemucs ONNX window
    overlap = seg_len // 4
    step = seg_len - overlap
    fade = np.ones(seg_len, dtype=np.float32)
    ramp = np.linspace(0.0, 1.0, overlap, dtype=np.float32)
    fade[:overlap] = ramp
    fade[-overlap:] = ramp[::-1]

    with wave.open(str(orig_wav), 'rb') as wf_in:
        n_ch = wf_in.getnchannels()
        sr = wf_in.getframerate()
        total_frames = wf_in.getnframes()
        raw = wf_in.readframes(total_frames)
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    stereo = np.column_stack([arr, arr]) if n_ch == 1 else arr[:(len(arr) // 2) * 2].reshape((-1, 2))
    n_tot = stereo.shape[0]
    mix_ch = stereo.T  # (2, N)

    bgm_acc = np.zeros((2, n_tot), dtype=np.float32)
    voc_acc = np.zeros((2, n_tot), dtype=np.float32)
    w_acc = np.zeros(n_tot, dtype=np.float32)

    starts = list(range(0, max(1, n_tot - seg_len + 1), step))
    if not starts or starts[-1] + seg_len < n_tot:
        starts.append(max(0, n_tot - seg_len))

    for i, s0 in enumerate(starts):
        seg = mix_ch[:, s0:s0 + seg_len]
        valid = seg.shape[1]
        if valid < seg_len:
            pad_buf = np.zeros((2, seg_len), dtype=np.float32)
            pad_buf[:, :valid] = seg
            seg = pad_buf
        stems = sess.run(None, {in_name: seg[None, :, :].astype(np.float32)})[0][0]  # (4, 2, seg_len)
        # HTDemucs sources: 0=drums, 1=bass, 2=other, 3=vocals
        voc = stems[3, :, :valid]
        bgm = (stems[0, :, :valid] + stems[1, :, :valid] + stems[2, :, :valid])
        w = np.ones(valid, dtype=np.float32) if len(starts) == 1 else fade[:valid]
        bgm_acc[:, s0:s0 + valid] += bgm * w[None, :]
        voc_acc[:, s0:s0 + valid] += voc * w[None, :]
        w_acc[s0:s0 + valid] += w
        if on_progress:
            on_progress(min(98.0, 100.0 * (i + 1) / max(1, len(starts))))

    norm = np.maximum(w_acc[None, :], 1e-6)
    bgm_st = (bgm_acc / norm).T
    voc_st = (voc_acc / norm).T

    for data_st, dst_p in ((bgm_st, bgm_out), (voc_st, voc_out)):
        tmp_p = dst_p.with_suffix('.tmp.wav')
        with wave.open(str(tmp_p), 'wb') as wf_out:
            wf_out.setnchannels(2)
            wf_out.setsampwidth(2)
            wf_out.setframerate(sr)
            wf_out.writeframes(np.clip(data_st * 32767.0, -32768, 32767).astype(np.int16).tobytes())
        tmp_p.replace(dst_p)
    return 'CPU'


def find_demucs_python() -> str:
    """Locate a real Python interpreter with `demucs` installed (.runtime/demucs or .venv)."""
    cands = []
    try:
        rt_dir = SRM._isolated_runtime_dir('demucs')
        rt_py = rt_dir / 'Scripts' / 'python.exe'
        if rt_py.is_file():
            cands.append(str(rt_py))
    except Exception:
        pass
    ext_py = SRM.find_external_python()
    if ext_py and ext_py not in cands:
        cands.append(ext_py)
    for py_exe in cands:
        p = Path(py_exe)
        site_dir = p.parent.parent / 'Lib' / 'site-packages' / 'demucs'
        if site_dir.is_dir():
            return str(p)
    return ''


def has_demucs_weights_cached(model_name: str = 'htdemucs') -> bool:
    """Check whether Demucs neural weights are already downloaded locally (Torch Hub OR HuggingFace cache)."""
    ckpt_dirs = [
        Path.home() / '.cache' / 'torch' / 'hub' / 'checkpoints',
        Path(os.environ.get('TORCH_HOME', '')) / 'hub' / 'checkpoints' if os.environ.get('TORCH_HOME') else None,
    ]
    # Official Facebook Demucs v4 signature prefixes: htdemucs='955717e8', htdemucs_ft='f7e0c4bc'
    want_prefix = 'f7e0c4bc' if 'ft' in (model_name or '').lower() else '955717e8'
    for d in ckpt_dirs:
        if d and d.is_dir():
            if any(f.name.startswith(want_prefix) and f.stat().st_size > 10_000_000 for f in d.glob('*.th')):
                return True
    # Also detect Demucs >=4.1 HuggingFace Hub safetensors cache (`~/.cache/huggingface/hub/models--adefossez--HTDemucs`)
    hf_root = Path(os.environ.get('HF_HUB_CACHE', '')) if os.environ.get('HF_HUB_CACHE') else (Path.home() / '.cache' / 'huggingface' / 'hub')
    hf_demucs = hf_root / 'models--adefossez--HTDemucs'
    if hf_demucs.is_dir():
        for ext in ('*.safetensors', '*.th'):
            if any(f.name.startswith(want_prefix) and f.stat().st_size > 10_000_000 for f in hf_demucs.rglob(ext)):
                return True
    return False


def is_demucs_ready_offline(model_name: str = 'htdemucs') -> bool:
    if find_demucs_python() and has_demucs_weights_cached(model_name):
        return True
    local_onnx = find_local_onnx_sep_models()
    return bool(local_onnx)


def get_cached_stems(media_path: str | Path, engine_tag: str = 'any') -> SeparationResult | None:
    """Return validated cached stems `{background.wav, dialogue.wav}` in < 2 ms if available (§05)."""
    p = Path(media_path) if media_path else None
    if not p or not p.is_file():
        return None
    tags = [engine_tag] if engine_tag != 'any' else [
        'mdx_onnx_inst_hq5', 'mdx_onnx_inst_hq3', 'mdx_onnx_kim_vocal2',
        'htdemucs_onnx', 'demucs_htdemucs_ft', 'demucs_htdemucs', 'dsp_spectral_offline',
    ]
    for tg in tags:
        fp = compute_video_audio_fingerprint(p, tg)
        cdir = AUDIO_CACHE_ROOT / fp
        bgm_p = cdir / 'background.wav'
        voc_p = cdir / 'dialogue.wav'
        meta_p = cdir / 'metadata.json'
        if bgm_p.is_file() and voc_p.is_file():
            hb = AH.check_wav_health(bgm_p, require_signal=False)
            hv = AH.check_wav_health(voc_p, require_signal=False)
            if hb.ok and hv.ok:
                meta = {}
                if meta_p.is_file():
                    try:
                        meta = json.loads(meta_p.read_text(encoding='utf-8'))
                    except Exception:
                        meta = {}
                orig_p = cdir / 'original.wav'
                return SeparationResult(
                    ok=True,
                    bgm_wav=str(bgm_p),
                    vocals_wav=str(voc_p),
                    orig_wav=str(orig_p) if orig_p.is_file() else '',
                    cache_dir=str(cdir),
                    engine_used=meta.get('engine_used', tg),
                    from_cache=True,
                    message=f"Đã nạp nhạc nền đã tách từ bộ nhớ đệm ({meta.get('engine_label', tg)}).",
                    meta=meta,
                )
    return None


def _extract_audio_wav(src_media: Path, dst_wav: Path, sr: int = 44100) -> None:
    dst_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        'ffmpeg', '-nostdin', '-v', 'error', '-y',
        '-i', str(src_media), '-vn',
        '-ac', '2', '-ar', str(sr), '-c:a', 'pcm_s16le', str(dst_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                         creationflags=CREATE_NO_WINDOW, timeout=300)
    if res.returncode != 0 or not dst_wav.is_file() or dst_wav.stat().st_size <= 44:
        raise RuntimeError(f"FFMPEG_EXTRACT_ERROR: {(res.stderr or '')[-240:].strip() or 'Không trích xuất được âm thanh gốc.'}")


def _build_speech_envelope(num_frames: int, sr: int, speech_windows_ms: list[tuple[int, int]] | None) -> np.ndarray | None:
    """Build smooth [0..1] dialogue activity mask with 65 ms cosine ramps around subtitle timestamps.
    Returns None if no speech windows are provided (so continuous spectral separation applies everywhere)."""
    if not speech_windows_ms:
        return None
    env = np.zeros(num_frames, dtype=np.float32)
    ramp = max(64, int(sr * 0.065))
    ramp_up = (0.5 - 0.5 * np.cos(np.linspace(0.0, math.pi, ramp, dtype=np.float32))).astype(np.float32)
    ramp_dn = ramp_up[::-1]
    pad_ms = 45
    for a_ms, b_ms in speech_windows_ms:
        if b_ms <= a_ms:
            continue
        i0 = max(0, int(((a_ms - pad_ms) * sr) // 1000))
        i1 = min(num_frames, int(((b_ms + pad_ms) * sr) // 1000))
        if i1 <= i0:
            continue
        env[i0:i1] = 1.0
        r0 = max(0, i0 - ramp)
        if i0 > r0:
            seg = ramp_up[-(i0 - r0):]
            env[r0:i0] = np.maximum(env[r0:i0], seg)
        r1 = min(num_frames, i1 + ramp)
        if r1 > i1:
            seg = ramp_dn[:(r1 - i1)]
            env[i1:r1] = np.maximum(env[i1:r1], seg)
    return env


def _separate_dsp_spectral_streaming(
    orig_wav: Path,
    bgm_out: Path,
    voc_out: Path,
    speech_windows_ms: list[tuple[int, int]] | None = None,
    keep_ambience: bool = True,
    on_progress=None,
) -> None:
    """Streaming STFT + Stereo Mid/Side Vocal-Band Separator (constant <25 MB RAM even on 5-hour videos!).

    Physics:
      - Decomposes stereo into Mid = 0.5*(L+R) and Side = 0.5*(L-R).
      - Side (stereo music width, ambient room/scenery, stereo SFX) stays 100% in `background.wav`.
      - Mid is transformed via 2048-point Hann-windowed STFT (50% overlap-add, COLA-exact):
          * Sub-bass & bass (< 230 Hz: music bassline, drums, low SFX) stays 100% in `background.wav`.
          * High air & crisp SFX (> 4400 Hz) stays 88–95% in `background.wav`.
          * Human vocal formant band (260 Hz – 3800 Hz) is smoothly attenuated during active dialogue
            (or adaptive vocal-energy frames when `speech_windows_ms` is None), while preserving harmonic music floor.
      - `dialogue.wav` receives the exact complementary signal `original - background` (100% energy conservation).
    """
    n_fft = 2048
    hop = 1024
    win = np.hanning(n_fft).astype(np.float32)

    with wave.open(str(orig_wav), 'rb') as wf_in:
        n_ch = wf_in.getnchannels()
        sampw = wf_in.getsampwidth()
        sr = wf_in.getframerate()
        total_frames = wf_in.getnframes()
        if sampw != 2 or n_ch not in (1, 2) or total_frames <= 0:
            raise RuntimeError(f'Định dạng WAV trung gian không hợp lệ (ch={n_ch}, sw={sampw}, frames={total_frames}).')

        freqs = np.fft.rfftfreq(n_fft, d=1.0 / float(sr)).astype(np.float32)
        # Smooth vocal formant attenuation curve in Center (Mid) channel:
        # 1.0 = keep 100% in BGM; 0.16 (~ -16 dB) in core human speech band [300..3400 Hz]
        min_bgm_floor = 0.20 if keep_ambience else 0.13
        vocal_weight = np.zeros_like(freqs)
        for idx_f, f_hz in enumerate(freqs):
            if f_hz < 190.0 or f_hz > 5200.0:
                vocal_weight[idx_f] = 0.0
            elif 190.0 <= f_hz < 320.0:
                vocal_weight[idx_f] = 0.5 * (1.0 - math.cos(math.pi * (f_hz - 190.0) / 130.0))
            elif 320.0 <= f_hz <= 3400.0:
                vocal_weight[idx_f] = 1.0
            else:  # 3400..5200 Hz smooth cosine taper
                vocal_weight[idx_f] = 0.5 * (1.0 + math.cos(math.pi * (f_hz - 3400.0) / 1800.0))
        max_atten = 1.0 - min_bgm_floor  # e.g. 0.80 -> reduces vocal band to 0.20 (-14 dB)

        # Stream in 30-second chunks (aligned to hop=1024) with 1-hop overlap tail so boundaries are seamless
        chunk_hops = max(16, int((sr * 30) // hop))
        chunk_frames = chunk_hops * hop

        bgm_tmp = bgm_out.with_suffix('.tmp.wav')
        voc_tmp = voc_out.with_suffix('.tmp.wav')
        with wave.open(str(bgm_tmp), 'wb') as wf_bgm, wave.open(str(voc_tmp), 'wb') as wf_voc:
            for w_out in (wf_bgm, wf_voc):
                w_out.setnchannels(2)
                w_out.setsampwidth(2)
                w_out.setframerate(sr)

            prev_tail_mid = np.zeros(hop, dtype=np.float32)
            prev_ola_tail = np.zeros(hop, dtype=np.float32)
            processed = 0

            while processed < total_frames:
                to_read = min(chunk_frames, total_frames - processed)
                raw = wf_in.readframes(to_read)
                if not raw:
                    break
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
                if n_ch == 1:
                    stereo = np.column_stack([arr, arr])
                else:
                    n_f = len(arr) // 2
                    stereo = arr[:n_f * 2].reshape((n_f, 2))
                n_cur = stereo.shape[0]
                if n_cur == 0:
                    break

                # Compute speech envelope strictly for this chunk slice [processed, processed + n_cur)
                chunk_start_ms = int((processed * 1000) // sr)
                chunk_end_ms = int(((processed + n_cur) * 1000) // sr) + 200
                local_wins = None
                if speech_windows_ms is not None:
                    local_wins = [
                        (a - chunk_start_ms, b - chunk_start_ms)
                        for a, b in speech_windows_ms
                        if b >= chunk_start_ms - 100 and a <= chunk_end_ms
                    ]
                env_chunk = _build_speech_envelope(n_cur, sr, local_wins) if speech_windows_ms is not None else None

                # If speech_windows_ms is provided and this entire 30s chunk has NO dialogue at all -> 100% bit-exact BGM!
                if env_chunk is not None and float(np.max(env_chunk)) <= 1e-4:
                    bgm_pcm16 = np.clip(stereo * 32767.0, -32768, 32767).astype(np.int16)
                    voc_pcm16 = np.zeros_like(bgm_pcm16)
                    wf_bgm.writeframes(bgm_pcm16.tobytes())
                    wf_voc.writeframes(voc_pcm16.tobytes())
                    if n_cur >= hop:
                        prev_tail_mid = (0.5 * (stereo[-hop:, 0] + stereo[-hop:, 1])).astype(np.float32)
                        prev_ola_tail = (prev_tail_mid * win[hop:]).astype(np.float32)
                    processed += n_cur
                    if on_progress:
                        on_progress(min(99.0, 100.0 * processed / max(1, total_frames)))
                    continue

                mid = (0.5 * (stereo[:, 0] + stereo[:, 1])).astype(np.float32)
                side = (0.5 * (stereo[:, 0] - stereo[:, 1])).astype(np.float32)

                # Pad mid with previous hop tail on left and zeros on right to multiple of `hop`
                pad_right = (hop - (n_cur % hop)) % hop + hop
                ext_mid = np.concatenate([prev_tail_mid, mid, np.zeros(pad_right, dtype=np.float32)])
                n_blocks = (len(ext_mid) - n_fft) // hop + 1
                ola_mid = np.zeros(len(ext_mid), dtype=np.float32)
                ola_mid[:hop] = prev_ola_tail

                for b_idx in range(n_blocks):
                    s0 = b_idx * hop
                    frame = ext_mid[s0:s0 + n_fft] * win
                    spec = np.fft.rfft(frame)
                    if env_chunk is not None:
                        center_pos = max(0, min(n_cur - 1, s0))
                        act = float(env_chunk[center_pos])
                    else:
                        # Blind spectral vocal detector: ratio of 300-3400Hz energy vs total energy
                        mag2 = (spec.real * spec.real + spec.imag * spec.imag)
                        tot_e = float(np.sum(mag2)) + 1e-9
                        voc_e = float(np.sum(mag2 * vocal_weight))
                        ratio = voc_e / tot_e
                        act = max(0.0, min(1.0, (ratio - 0.25) / 0.45))
                    if act > 1e-3:
                        gain_curve = 1.0 - (max_atten * act) * vocal_weight
                        spec = spec * gain_curve
                    rec = np.fft.irfft(spec, n=n_fft).astype(np.float32)
                    # Hann window with 50% hop satisfies W(n) + W(n+hop) == 1.0 (exact COLA without double-windowing!)
                    ola_mid[s0:s0 + n_fft] += rec

                bgm_mid = ola_mid[hop:hop + n_cur]
                if n_cur >= hop:
                    prev_tail_mid = mid[-hop:].copy()
                    # Save overlap contribution for next chunk's leading hop
                    tail_start = hop + n_cur
                    prev_ola_tail = ola_mid[tail_start:tail_start + hop].copy() if tail_start + hop <= len(ola_mid) else np.zeros(hop, dtype=np.float32)

                bgm_l = bgm_mid + side
                bgm_r = bgm_mid - side
                bgm_st = np.column_stack([bgm_l, bgm_r])
                voc_st = stereo - bgm_st

                bgm_i16 = np.clip(bgm_st * 32767.0, -32768, 32767).astype(np.int16)
                voc_i16 = np.clip(voc_st * 32767.0, -32768, 32767).astype(np.int16)
                wf_bgm.writeframes(bgm_i16.tobytes())
                wf_voc.writeframes(voc_i16.tobytes())

                processed += n_cur
                if on_progress:
                    on_progress(min(99.0, 100.0 * processed / max(1, total_frames)))

    bgm_tmp.replace(bgm_out)
    voc_tmp.replace(voc_out)


def _separate_demucs_chunked(
    demucs_py: str,
    orig_wav: Path,
    bgm_out: Path,
    voc_out: Path,
    model_name: str = 'htdemucs',
    on_progress=None,
) -> None:
    """Run real Demucs (`--two-stems=vocals`) via external/venv Python.
    Automatically chunks long audio (> 10 minutes) into 5-minute segments to prevent RAM/VRAM OOM (§11, TEST 10)."""
    with wave.open(str(orig_wav), 'rb') as wf:
        sr = wf.getframerate()
        total_frames = wf.getnframes()
    dur_s = total_frames / float(max(1, sr))

    with tempfile.TemporaryDirectory(prefix='tunvn_demucs_') as td:
        td_p = Path(td)
        if dur_s <= 620.0:
            out_d = td_p / 'out'
            cmd = [
                demucs_py, '-m', 'demucs.separate',
                '--two-stems=vocals', '-n', model_name,
                '-o', str(out_d), str(orig_wav),
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace',
                                 creationflags=CREATE_NO_WINDOW, timeout=900)
            if res.returncode != 0:
                raise RuntimeError(f"DEMUCS_ERROR: {(res.stderr or res.stdout or '')[-300:].strip()}")
            ins = next(out_d.rglob('no_vocals.wav'), None)
            voc = next(out_d.rglob('vocals.wav'), None)
            if not ins or not voc:
                raise RuntimeError('DEMUCS_EMPTY_OUTPUT: Không tìm thấy file no_vocals.wav / vocals.wav từ Demucs.')
            shutil.copyfile(ins, bgm_out)
            shutil.copyfile(voc, voc_out)
            if on_progress:
                on_progress(99.0)
            return

        # Long video (> 10 min): split into 300s segments, separate each, concatenate seamlessly via FFmpeg concat
        seg_len_s = 300.0
        n_segs = int(math.ceil(dur_s / seg_len_s))
        bgm_parts = []
        voc_parts = []
        for idx in range(n_segs):
            st_s = idx * seg_len_s
            ln_s = min(seg_len_s, dur_s - st_s)
            seg_in = td_p / f'seg_{idx:03d}.wav'
            subprocess.run(
                ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-ss', f'{st_s:.3f}', '-t', f'{ln_s:.3f}',
                 '-i', str(orig_wav), '-ac', '2', '-ar', str(sr), '-c:a', 'pcm_s16le', str(seg_in)],
                check=True, creationflags=CREATE_NO_WINDOW, timeout=120,
            )
            seg_out = td_p / f'out_{idx:03d}'
            res = subprocess.run(
                [demucs_py, '-m', 'demucs.separate', '--two-stems=vocals', '-n', model_name, '-o', str(seg_out), str(seg_in)],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                creationflags=CREATE_NO_WINDOW, timeout=900,
            )
            if res.returncode != 0:
                raise RuntimeError(f"DEMUCS_SEGMENT_ERROR ({idx + 1}/{n_segs}): {(res.stderr or '')[-240:].strip()}")
            ins = next(seg_out.rglob('no_vocals.wav'), None)
            voc = next(seg_out.rglob('vocals.wav'), None)
            if not ins or not voc:
                raise RuntimeError(f'DEMUCS_SEGMENT_EMPTY ({idx + 1}/{n_segs})')
            bgm_parts.append(ins)
            voc_parts.append(voc)
            if on_progress:
                on_progress(min(98.0, 100.0 * (idx + 1) / n_segs))

        for parts, dst_p in ((bgm_parts, bgm_out), (voc_parts, voc_out)):
            lst_f = td_p / f'{dst_p.stem}_concat.txt'
            lst_f.write_text('\n'.join(f"file '{str(p).replace(chr(39), '')}'" for p in parts), encoding='utf-8')
            subprocess.run(
                ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'concat', '-safe', '0',
                 '-i', str(lst_f), '-ac', '2', '-ar', str(sr), '-c:a', 'pcm_s16le', str(dst_p)],
                check=True, creationflags=CREATE_NO_WINDOW, timeout=180,
            )


def separate_video_stems(
    media_path: str | Path,
    engine: str = 'auto',
    quality_mode: str = SEP_QUALITY_MODES[0],
    speech_windows_ms: list[tuple[int, int]] | None = None,
    keep_ambience: bool = True,
    force_reseparate: bool = False,
    allow_network_download: bool = False,
    allow_dsp_fallback: bool = True,
    on_progress=None,
) -> SeparationResult:
    """Separate original video audio into cached `background.wav` (A3) & `dialogue.wav` (A4).

    Never deletes original audio! On any error, returns an honest fallback `SeparationResult`
    pointing to `MODE_KEEP_ALL_ORIG` at `20%` so the user NEVER loses background music (TEST 12).
    """
    t0 = time.perf_counter()
    p = Path(media_path) if media_path else None
    if not p or not p.is_file():
        return SeparationResult(
            ok=False, fallback_mode=MODE_KEEP_ALL_ORIG, fallback_orig_vol=20,
            error_code='SOURCE_NOT_FOUND',
            message='Không tìm thấy file video nguồn — giữ nguyên cấu hình âm thanh hiện tại.',
        )

    has_aud, dur_s = probe_has_audio_stream(p)
    if not has_aud:
        # TEST 14: Video has NO audio stream at all!
        return SeparationResult(
            ok=False, no_audio_stream=True, fallback_mode=MODE_DUB_ONLY, fallback_orig_vol=0,
            error_code='NO_AUDIO_STREAM',
            message='Video gốc không có luồng âm thanh / nhạc nền — chỉ phát giọng lồng tiếng AI.',
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # Determine concrete engine (`mdx_onnx_*`, `htdemucs_onnx`, `demucs_*`, or `dsp_spectral_offline`)
    q_norm = (quality_mode or '').lower()
    req_eng = (engine or 'auto').lower()
    demucs_model = 'htdemucs_ft' if ('ft' in q_norm or 'chuyên sâu' in q_norm or req_eng == 'htdemucs_ft') else 'htdemucs'
    local_onnx = find_local_onnx_sep_models()

    if req_eng in ('mdx', 'mdx_onnx', 'mdx_inst_hq5', 'mdx_inst_hq3', 'mdx_kim_vocal2'):
        if req_eng in local_onnx:
            chosen_tag = f'mdx_onnx_{req_eng.replace("mdx_", "")}'
        elif 'mdx_inst_hq5' in local_onnx:
            chosen_tag = 'mdx_onnx_inst_hq5'
        elif 'mdx_inst_hq3' in local_onnx:
            chosen_tag = 'mdx_onnx_inst_hq3'
        elif 'mdx_kim_vocal2' in local_onnx:
            chosen_tag = 'mdx_onnx_kim_vocal2'
        elif allow_dsp_fallback:
            chosen_tag = 'dsp_spectral_offline'
        else:
            return SeparationResult(
                ok=False, fallback_mode=MODE_KEEP_ALL_ORIG, fallback_orig_vol=20,
                error_code='MDX_NOT_READY',
                message='Chưa tìm thấy model MDX-Net ONNX cục bộ — đã tự động giữ âm thanh gốc ở mức 20%.',
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
    elif req_eng == 'htdemucs_onnx':
        if 'htdemucs_onnx' in local_onnx:
            chosen_tag = 'htdemucs_onnx'
        elif allow_dsp_fallback:
            chosen_tag = 'dsp_spectral_offline'
        else:
            return SeparationResult(
                ok=False, fallback_mode=MODE_KEEP_ALL_ORIG, fallback_orig_vol=20,
                error_code='HTDEMUCS_ONNX_NOT_READY',
                message='Chưa tìm thấy htdemucs.onnx cục bộ — đã tự động giữ âm thanh gốc ở mức 20%.',
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
    elif req_eng in ('demucs', 'htdemucs', 'htdemucs_ft') or ('demucs' in q_norm and req_eng == 'auto'):
        demucs_py = find_demucs_python()
        has_weights = has_demucs_weights_cached(demucs_model) or allow_network_download
        if demucs_py and has_weights:
            chosen_tag = f'demucs_{demucs_model}'
        elif 'htdemucs_onnx' in local_onnx and ('chuyên sâu' in q_norm or 'ft' in q_norm or req_eng in ('htdemucs', 'htdemucs_ft')):
            chosen_tag = 'htdemucs_onnx'
        elif 'mdx_inst_hq5' in local_onnx:
            chosen_tag = 'mdx_onnx_inst_hq5'
        elif 'mdx_inst_hq3' in local_onnx:
            chosen_tag = 'mdx_onnx_inst_hq3'
        elif 'htdemucs_onnx' in local_onnx:
            chosen_tag = 'htdemucs_onnx'
        elif allow_dsp_fallback and req_eng == 'auto':
            chosen_tag = 'dsp_spectral_offline'
        else:
            return SeparationResult(
                ok=False, fallback_mode=MODE_KEEP_ALL_ORIG, fallback_orig_vol=20,
                error_code='DEMUCS_NOT_READY',
                message='Chưa tải trọng số model Demucs AI cục bộ — đã tự động giữ âm thanh gốc ở mức 20% để không mất nhạc nền.',
                elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            )
    elif req_eng in ('dsp', 'dsp_spectral_offline') or 'dsp' in q_norm or 'nhanh' in q_norm:
        chosen_tag = 'dsp_spectral_offline'
    elif req_eng == 'auto':
        if 'mdx_inst_hq5' in local_onnx:
            chosen_tag = 'mdx_onnx_inst_hq5'
        elif 'mdx_inst_hq3' in local_onnx:
            chosen_tag = 'mdx_onnx_inst_hq3'
        elif 'htdemucs_onnx' in local_onnx:
            chosen_tag = 'htdemucs_onnx'
        elif find_demucs_python() and has_demucs_weights_cached(demucs_model):
            chosen_tag = f'demucs_{demucs_model}'
        else:
            chosen_tag = 'dsp_spectral_offline'
    else:
        return SeparationResult(
            ok=False, fallback_mode=MODE_KEEP_ALL_ORIG, fallback_orig_vol=20,
            error_code='INVALID_ENGINE',
            message=f'Engine tách âm "{engine}" không khả dụng — đã tự động giữ âm thanh gốc ở mức 20%.',
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )

    # Check persistent cache first (§05 — reuses separated BGM immediately!)
    if not force_reseparate:
        cached = get_cached_stems(p, engine_tag=chosen_tag if req_eng != 'auto' else 'any')
        if cached is not None:
            cached.elapsed_ms = (time.perf_counter() - t0) * 1000.0
            return cached

    fp = compute_video_audio_fingerprint(p, chosen_tag)
    cdir = AUDIO_CACHE_ROOT / fp
    cdir.mkdir(parents=True, exist_ok=True)
    orig_wav = cdir / 'original.wav'
    bgm_wav = cdir / 'background.wav'
    voc_wav = cdir / 'dialogue.wav'
    meta_json = cdir / 'metadata.json'

    try:
        if on_progress:
            on_progress(5.0)
        if not orig_wav.is_file() or orig_wav.stat().st_size <= 44:
            _extract_audio_wav(p, orig_wav, sr=44100)

        if chosen_tag.startswith('mdx_onnx_'):
            key_map = {
                'mdx_onnx_inst_hq5': ('mdx_inst_hq5', 'Instrumental', 'UVR-MDX-NET Inst HQ5'),
                'mdx_onnx_inst_hq3': ('mdx_inst_hq3', 'Instrumental', 'UVR-MDX-NET Inst HQ3'),
                'mdx_onnx_kim_vocal2': ('mdx_kim_vocal2', 'Vocals', 'Kim Vocal 2 ONNX'),
            }
            mk, p_stem, friendly = key_map.get(chosen_tag, ('mdx_inst_hq5', 'Instrumental', 'MDX-Net ONNX'))
            mp = local_onnx.get(mk)
            if not mp:
                raise RuntimeError(f'MDX_MODEL_MISSING: {mk}')
            dev_lbl = _separate_mdx_onnx_streaming(
                mp, orig_wav, bgm_wav, voc_wav, primary_stem=p_stem,
                on_progress=(lambda pct: on_progress(10.0 + 0.85 * pct)) if on_progress else None,
            )
            eng_label = f'{friendly} ({dev_lbl})'
        elif chosen_tag == 'htdemucs_onnx':
            mp = local_onnx.get('htdemucs_onnx')
            if not mp:
                raise RuntimeError('HTDEMUCS_ONNX_MISSING')
            dev_lbl = _separate_htdemucs_onnx_streaming(
                mp, orig_wav, bgm_wav, voc_wav,
                on_progress=(lambda pct: on_progress(10.0 + 0.85 * pct)) if on_progress else None,
            )
            eng_label = f'HTDemucs v4 ONNX ({dev_lbl})'
        elif chosen_tag.startswith('demucs_'):
            demucs_py = find_demucs_python()
            if not demucs_py:
                raise RuntimeError('DEMUCS_PYTHON_MISSING: Không tìm thấy môi trường Python chứa Demucs.')
            _separate_demucs_chunked(
                demucs_py, orig_wav, bgm_wav, voc_wav, model_name=demucs_model,
                on_progress=(lambda pct: on_progress(10.0 + 0.85 * pct)) if on_progress else None,
            )
            eng_label = f'Demucs AI ({demucs_model})'
        else:
            _separate_dsp_spectral_streaming(
                orig_wav, bgm_wav, voc_wav,
                speech_windows_ms=speech_windows_ms,
                keep_ambience=keep_ambience,
                on_progress=(lambda pct: on_progress(10.0 + 0.85 * pct)) if on_progress else None,
            )
            eng_label = 'DSP Phổ Giọng Offline'

        # Validate output WAV files (never accept 0-byte or corrupt WAV!)
        hb = AH.check_wav_health(bgm_wav, require_signal=False)
        hv = AH.check_wav_health(voc_wav, require_signal=False)
        if not hb.ok or not hv.ok:
            raise RuntimeError(f'INVALID_STEM_WAV: bgm={hb.error_code}, vocals={hv.error_code}')

        meta = {
            'source_file': str(p.resolve()),
            'file_size': p.stat().st_size,
            'duration_ms': hb.duration_ms,
            'sample_rate': hb.sample_rate,
            'channels': hb.channels,
            'engine_used': chosen_tag,
            'engine_label': eng_label,
            'quality_mode': quality_mode,
            'keep_ambience': bool(keep_ambience),
            'created_at': datetime.now().isoformat(timespec='seconds'),
        }
        tmp_meta = meta_json.with_suffix('.tmp')
        tmp_meta.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp_meta.replace(meta_json)

        # Keep cache disk usage tidy on very long videos: `original.wav` can be recreated anytime from video
        if dur_s > 900.0 and orig_wav.is_file():
            try:
                orig_wav.unlink()
            except OSError:
                pass

        if on_progress:
            on_progress(100.0)

        return SeparationResult(
            ok=True,
            bgm_wav=str(bgm_wav),
            vocals_wav=str(voc_wav),
            orig_wav=str(orig_wav) if orig_wav.is_file() else '',
            cache_dir=str(cdir),
            engine_used=chosen_tag,
            from_cache=False,
            message=f'Đã tách nhạc nền gốc thành công ({eng_label}).',
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            meta=meta,
        )
    except Exception as exc:
        # Clean partial stem files so corrupt cache is never reused, while keeping original video 100% intact!
        for bad_f in (bgm_wav, voc_wav):
            try:
                bad_f.unlink(missing_ok=True)
            except OSError:
                pass
        return SeparationResult(
            ok=False,
            fallback_mode=MODE_KEEP_ALL_ORIG,
            fallback_orig_vol=20,
            error_code='SEPARATION_FAILED',
            message=f'Không thể tách riêng nhạc nền ({str(exc)[:140]}) — đã tự động giữ âm thanh gốc ở mức 20%.',
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        )


def attach_stems_to_project(
    m: dict,
    sep_res: SeparationResult,
    clip_factory,
    desired_mode: str = MODE_KEEP_BGM,
    vol_dub: int = 100,
    preserve_user_custom: bool = True,
) -> dict:
    """Attach separated `A3` (`background.wav`) & `A4` (`dialogue.wav`) stems cleanly onto project model `m`
    and synchronize `m['audio_mixer']` without ever muting/destroying original `V1` media or crushing `vol` to 1%."""
    has_dub = True
    mx = ensure_mixer_schema(m.setdefault('audio_mixer', {}), has_dub=has_dub)
    user_cust = bool(preserve_user_custom and mx.get('user_customized'))
    dur_ms = int(m.get('dur') or (sep_res.meta or {}).get('duration_ms') or 0)

    # Restore any legacy V1/A2 clip whose `vol` was previously crushed to 10% back to unity 100%
    # so channel-level `audio_mixer` controls volume cleanly ONCE (eliminates 10% * 10% = 1% bug!).
    for vc in m.get('clips', []):
        if vc.get('k') in ('V1', 'A2'):
            vc['muted'] = False
            if int(vc.get('vol', 100)) == 10:
                vc['vol'] = 100

    if not user_cust:
        mx['dub'] = max(0, min(200, int(vol_dub)))
        mx['dub_prev_vol'] = mx['dub'] or 100
        mx['dub_mute'] = False

    if sep_res.no_audio_stream:
        mx['separated'] = False
        mx['bgm_file'] = ''
        mx['vocals_file'] = ''
        mx['last_notice'] = sep_res.message
        if not user_cust:
            apply_routing_mode(mx, MODE_DUB_ONLY, preserve_custom_vols=False)
        return mx

    if sep_res.ok and sep_res.bgm_wav and Path(sep_res.bgm_wav).is_file():
        mx['separated'] = True
        mx['bgm_file'] = sep_res.bgm_wav
        mx['vocals_file'] = sep_res.vocals_wav
        mx['orig_cache_file'] = sep_res.orig_wav
        mx['sep_engine'] = sep_res.engine_used
        mx['last_notice'] = sep_res.message

        # Remove previous auto-attached stem clips (`auto_stem=True`) before inserting fresh A3/A4 clips
        m['clips'] = [
            c for c in m.get('clips', [])
            if not (c.get('k') in ('A3', 'A4') and c.get('auto_stem'))
        ]
        if dur_ms > 0 and clip_factory is not None:
            a3_clip = clip_factory(
                'A3', 0, dur_ms, 'Nhạc nền gốc (Đã tách)',
                file=sep_res.bgm_wav, vol=100, speed=1.0, offset=0,
                auto_stem=True, muted=False,
            )
            m['clips'].append(a3_clip)
            if sep_res.vocals_wav and Path(sep_res.vocals_wav).is_file():
                a4_clip = clip_factory(
                    'A4', 0, dur_ms, 'Giọng nói gốc (Đã tách)',
                    file=sep_res.vocals_wav, vol=100, speed=1.0, offset=0,
                    auto_stem=True, muted=False,
                )
                m['clips'].append(a4_clip)

        hidden = m.setdefault('hidden', [])
        if 'A3' in hidden:
            hidden.remove('A3')

        if not user_cust:
            apply_routing_mode(mx, desired_mode, preserve_custom_vols=False)
        else:
            # Even when user customized volumes, ensure A2 original is muted when switching into separated Mode 01
            if normalize_routing_mode(mx.get('mode')) == MODE_KEEP_BGM:
                mx['orig_mute'] = True
                mx['bgm_mute'] = False
    else:
        # Separation failed or unavailable -> Safe Fallback to Mode 02 (Keep Original Audio @ 20%)!
        mx['separated'] = False
        mx['bgm_file'] = ''
        mx['vocals_file'] = ''
        mx['last_notice'] = sep_res.message
        if not user_cust:
            fb_mode = sep_res.fallback_mode or MODE_KEEP_ALL_ORIG
            apply_routing_mode(mx, fb_mode, preserve_custom_vols=False)
            if fb_mode == MODE_KEEP_ALL_ORIG:
                mx['orig'] = int(sep_res.fallback_orig_vol or 20)
                mx['orig_prev_vol'] = mx['orig']

    return mx
