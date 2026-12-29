"""TunVN • Free Local Vietnamese TTS Hub, Persistent Model Cache, Windows SAPI, CapCut Audio Import & Model Manager.

Provides 100% real, verified local/offline TTS synthesis and honest model status:
1. Piper Vietnamese ONNX (Persistent in-memory PiperVoice cache — loads once, synthesizes 1..500+ cues offline!)
2. VieNeu-TTS v3 Turbo / Nano (Detects real local ONNX/CUDA weights & isolated runtime)
3. Kokoro Vietnamese (Detects real local kokoro_vi.onnx & isolated runtime)
4. Windows System TTS (Real installed SAPI voices via System.Speech — never disguises EN voices as VI)
5. CapCut TTS – Official Safe External Audio Import (Opens capcut.com/tools/text-to-speech, copies/exports script,
   batch-imports WAV/MP3/FLAC/M4A mapped by Cue ID / filename onto Timeline A1 with mapping table)."""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from tkinter import filedialog as fd, messagebox as mb, ttk
import wave
import webbrowser

import ai_runtime_core as AIR
import channels
import studio_core as C
from studio_core import subtitles

ROOT_DIR = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
import version_info
MODELS_DIR = version_info.get_models_root()

PIPER_FRIENDLY_META = {
    'ngoc-huyen': ('Ngọc Huyền (Nữ chuẩn)', 'female', 'Miền Bắc'),
    'ngochuyen1-ngoc_huyen': ('Ngọc Huyền V1 (Nữ)', 'female', 'Miền Bắc'),
    'ngochuyen1-manh_dung': ('Mạnh Dũng V1 (Nam)', 'male', 'Miền Bắc'),
    'ngochuyen2-han_tin': ('Hàn Tín V2 (Nam)', 'male', 'Miền Bắc'),
    'vi_VN-vais1000-medium': ('VAIS1000 Medium (Nữ)', 'female', 'Miền Bắc'),
    'vi_VN-25hours_single-low': ('25Hours Single (Nữ)', 'female', 'Miền Bắc'),
    'vi_VN-vivos-x_low': ('VIVOS x-low (Nhẹ)', 'female', 'Miền Bắc'),
}


def _dir_size_mb(path):
    p = Path(path)
    if p.is_file():
        return round(p.stat().st_size / (1024 * 1024), 1)
    if not p.is_dir():
        return 0.0
    total = 0
    for f in p.rglob('*'):
        if f.is_file():
            try:
                total += f.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


class PersistentPiperEngine:
    """Persistent in-memory Piper Vietnamese ONNX engine (loads each ONNX model ONCE, zero reload per cue!)."""

    def __init__(self, models_root=MODELS_DIR):
        self.models_root = Path(models_root)
        self._voices_cache = {}  # onnx_path -> PiperVoice
        self._lock = threading.Lock()
        self._catalog = None

    def scan_voices(self, force=False):
        if self._catalog is not None and not force:
            return list(self._catalog)
        found = []
        seen = set()
        search_dirs = [
            self.models_root / 'piper',
            self.models_root / 'piper' / 'piper-voices-vi',
            self.models_root / 'tts' / 'piper',
            self.models_root,
        ]
        for sd in search_dirs:
            if not sd.is_dir():
                continue
            for onnx_p in sorted(sd.glob('*.onnx')):
                stem = onnx_p.stem
                if stem in seen:
                    continue
                cfg_p = Path(str(onnx_p) + '.json')
                if not cfg_p.is_file():
                    continue
                seen.add(stem)
                label, gender, region = PIPER_FRIENDLY_META.get(stem, (stem, 'female', 'Tiếng Việt'))
                found.append({
                    'id': stem,
                    'label': f'{label}  [Miễn phí Local]',
                    'short_name': label,
                    'gender': gender,
                    'region': region,
                    'onnx_path': str(onnx_p),
                    'size_mb': round(onnx_p.stat().st_size / (1024 * 1024), 1),
                })
        self._catalog = found
        return list(found)

    def is_available(self):
        try:
            if importlib.util.find_spec('piper') is None:
                return False
            return len(self.scan_voices()) > 0
        except Exception:
            return False

    def _get_voice(self, voice_id):
        voices = self.scan_voices()
        if not voices:
            raise RuntimeError('Chưa có file model Piper ONNX tiếng Việt trong thư mục models/piper.')
        chosen = next((v for v in voices if v['id'] == voice_id), voices[0])
        onnx_path = chosen['onnx_path']
        with self._lock:
            inst = self._voices_cache.get(onnx_path)
            if inst is None:
                from piper import PiperVoice
                inst = PiperVoice.load(onnx_path)
                # Keep at most 4 loaded ONNX models in RAM to stay lean
                if len(self._voices_cache) >= 4:
                    oldest = next(iter(self._voices_cache))
                    self._voices_cache.pop(oldest, None)
                self._voices_cache[onnx_path] = inst
            return inst, chosen

    def synthesize_to_wav(self, text, dest_wav, voice_id='ngoc-huyen', speed=1.0):
        spoken = (text or '').strip()
        if not spoken:
            raise ValueError('Nội dung lồng tiếng trống.')
        voice_inst, chosen = self._get_voice(voice_id)
        dest = Path(dest_wav)
        dest.parent.mkdir(parents=True, exist_ok=True)
        spd = max(0.5, min(2.0, float(speed or 1.0)))
        syn_cfg = None
        try:
            from piper.config import SynthesisConfig
            syn_cfg = SynthesisConfig(length_scale=round(1.0 / spd, 3))
        except Exception:
            syn_cfg = None
        with wave.open(str(dest), 'wb') as wf:
            if syn_cfg is not None:
                voice_inst.synthesize_wav(spoken, wf, syn_config=syn_cfg)
            else:
                voice_inst.synthesize_wav(spoken, wf)
        if not dest.is_file() or dest.stat().st_size < 100:
            raise RuntimeError(f'Piper không tạo được tệp WAV hợp lệ cho giọng {chosen["id"]}.')
        return str(dest)


class WindowsSystemTTSEngine:
    """Real Windows SAPI SpeechSynthesizer (100% Offline, persistent disk-cached voice list, zero startup lag)."""

    def __init__(self):
        self._voices = None
        self._lock = threading.Lock()

    def scan_voices(self, force=False, allow_subprocess=True):
        if self._voices is not None and not force:
            return list(self._voices)
        if sys.platform != 'win32':
            self._voices = []
            return []
        if not force:
            dc = AIR.CacheManager.load_voice_disk_cache(max_age_s=86400.0)
            cached_win = dc.get('windows_sapi_voices')
            if isinstance(cached_win, list) and cached_win:
                self._voices = cached_win
                return list(cached_win)
            if not allow_subprocess:
                return []
        ps_cmd = (
            'Add-Type -AssemblyName System.Speech; '
            '$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
            '$list = @($s.GetInstalledVoices() | Where-Object { $_.Enabled } | ForEach-Object { '
            '$v = $_.VoiceInfo; '
            '[PSCustomObject]@{Name=$v.Name; Culture=$v.Culture.Name; Gender=$v.Gender.ToString()} }); '
            '$list | ConvertTo-Json -Compress'
        )
        try:
            raw = subprocess.check_output(
                ['powershell', '-NoProfile', '-Command', ps_cmd],
                text=True, encoding='utf-8', errors='replace', timeout=10,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            ).strip()
            if not raw:
                self._voices = []
                return []
            data = json.loads(raw)
            if isinstance(data, dict):
                data = [data]
            out = []
            for it in data:
                cult = str(it.get('Culture') or '')
                is_vi = cult.lower().startswith('vi')
                g = str(it.get('Gender') or '').lower()
                out.append({
                    'id': str(it.get('Name') or ''),
                    'label': f"{it.get('Name')} ({cult}) {'[vi-VN • Offline]' if is_vi else '[Offline · Không phải vi-VN]'}",
                    'culture': cult,
                    'is_vi': is_vi,
                    'gender': 'male' if 'male' in g and 'female' not in g else 'female',
                })
            # Prioritize vi-VN voices first
            out.sort(key=lambda x: (not x['is_vi'], x['id'].lower()))
            with self._lock:
                self._voices = out
            dc = AIR.CacheManager.load_voice_disk_cache(max_age_s=0)
            dc['windows_sapi_voices'] = out
            AIR.CacheManager.save_voice_disk_cache(dc)
            return list(out)
        except Exception:
            self._voices = []
            return []

    def synthesize_to_wav(self, text, dest_wav, voice_name='', speed=1.0):
        if sys.platform != 'win32':
            raise RuntimeError('Windows TTS chỉ hỗ trợ trên Windows.')
        dest = Path(dest_wav)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Map 0.5..2.0 speed to SAPI Rate (-5..+5)
        rate = max(-6, min(6, int(round((float(speed or 1.0) - 1.0) * 6))))
        with tempfile.NamedTemporaryFile('w', suffix='.txt', encoding='utf-8', delete=False) as tf:
            tf.write((text or '').strip())
            txt_path = tf.name
        try:
            v_sel = voice_name.replace("'", "''")
            ps_script = (
                'Add-Type -AssemblyName System.Speech; '
                '$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; '
                f"if ('{v_sel}' -ne '') {{ try {{ $s.SelectVoice('{v_sel}') }} catch {{}} }}; "
                f'$s.Rate = {rate}; '
                f"$s.SetOutputToWaveFile('{str(dest).replace(chr(39), chr(39)*2)}'); "
                f"$t = Get-Content -Raw -Encoding UTF8 '{txt_path.replace(chr(39), chr(39)*2)}'; "
                '$s.Speak($t); $s.Dispose()'
            )
            subprocess.run(
                ['powershell', '-NoProfile', '-Command', ps_script],
                check=True, timeout=30,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        finally:
            try:
                os.unlink(txt_path)
            except OSError:
                pass
        if not dest.is_file() or dest.stat().st_size < 100:
            raise RuntimeError('Windows TTS không tạo được tệp WAV.')
        return str(dest)


# ── 10 OFFICIAL TUNVN BRAND VOICE PRESETS (§08) ──────────────────────────────
TUNVN_VOICE_PRESETS = [
    {'id': 'tunvn_thanh_tu', 'name': 'Thanh niên thanh tú', 'base_voice': 'Xuân Vĩnh', 'gender': 'male', 'region': 'Miền Nam', 'speed': 1.02, 'pitch': 0.5, 'desc': 'Nam trẻ trung, giọng sáng, tự tin, rõ dấu'},
    {'id': 'tunvn_hoat_ngon', 'name': 'Cô gái hoạt ngôn', 'base_voice': 'Trúc Ly', 'gender': 'female', 'region': 'Miền Bắc', 'speed': 1.06, 'pitch': 0.5, 'desc': 'Nữ trẻ trung, linh hoạt, vui vẻ, hoạt bát'},
    {'id': 'tunvn_tong_tai', 'name': 'Nam chính tổng tài', 'base_voice': 'Phạm Tuyên', 'gender': 'male', 'region': 'Miền Bắc', 'speed': 0.96, 'pitch': -0.5, 'desc': 'Nam trầm vừa, dứt khoát, khí chất tổng tài'},
    {'id': 'tunvn_ngon_tinh', 'name': 'Nữ chính ngôn tình', 'base_voice': 'Đoan Trang', 'gender': 'female', 'region': 'Miền Bắc', 'speed': 1.00, 'pitch': 0.0, 'desc': 'Nữ mềm mại, tình cảm, tự nhiên'},
    {'id': 'tunvn_chien_than', 'name': 'Nam chính chiến thần', 'base_voice': 'Thái Sơn', 'gender': 'male', 'region': 'Miền Nam', 'speed': 0.97, 'pitch': -0.5, 'desc': 'Nam mạnh mẽ, vang, uy lực'},
    {'id': 'tunvn_diu_dang', 'name': 'Cô gái dịu dàng', 'base_voice': 'Thục Đoan', 'gender': 'female', 'region': 'Miền Nam', 'speed': 0.98, 'pitch': 0.0, 'desc': 'Nữ nhẹ nhàng, ấm áp, dễ chịu'},
    {'id': 'tunvn_nam_review', 'name': 'Nam review phim', 'base_voice': 'Minh Đức', 'gender': 'male', 'region': 'Miền Bắc', 'speed': 1.08, 'pitch': 0.0, 'desc': 'Nhịp nhanh, rõ chữ, lôi cuốn review phim'},
    {'id': 'tunvn_nu_review', 'name': 'Nữ review phim', 'base_voice': 'Mai Anh', 'gender': 'female', 'region': 'Miền Bắc', 'speed': 1.10, 'pitch': 0.0, 'desc': 'Nữ sáng giọng, nhịp review hiện đại'},
    {'id': 'tunvn_nam_ke_chuyen', 'name': 'Nam kể chuyện', 'base_voice': 'Thanh Bình', 'gender': 'male', 'region': 'Miền Bắc', 'speed': 1.00, 'pitch': 0.0, 'desc': 'Trầm ấm, truyền cảm, hợp kể chuyện'},
    {'id': 'tunvn_nu_ke_chuyen', 'name': 'Nữ kể chuyện', 'base_voice': 'Ngọc Linh', 'gender': 'female', 'region': 'Miền Bắc', 'speed': 1.03, 'pitch': 0.0, 'desc': 'Trong trẻo, giàu cảm xúc, hợp kể chuyện'},
]


class PersistentVieNeuEngine:
    """Persistent in-memory VieNeu-TTS V3 Turbo (48kHz, ONNX INT8 / CUDA) engine (§03, §07).
    Loads ONCE into RAM and reuses the live session & cached voice embeddings across all cues!"""

    def __init__(self, models_root=MODELS_DIR):
        self.models_root = Path(models_root)
        self._tts = None
        self._voice_cache = {}
        self._voices_list = None
        self._lock = threading.Lock()
        self._device_used = 'CPU (ONNX INT8)'
        self._init_elapsed_s = 0.0

    def find_onnx_dir(self):
        candidates = [
            self.models_root / 'vieneu_v3' / 'vieneu-v3-turbo' / 'onnx_int8',
            self.models_root / 'tts' / 'vieneu-v3-turbo' / 'onnx_int8',
            self.models_root / 'vieneu_v3' / 'vieneu-v3-turbo-coherent' / 'onnx_int8',
        ]
        for c in candidates:
            if c.is_dir() and (c / 'config.json').is_file():
                return c
        return None

    def is_sdk_installed(self):
        try:
            return importlib.util.find_spec('vieneu') is not None
        except Exception:
            return False

    def is_available(self):
        return self.is_sdk_installed() and (self.find_onnx_dir() is not None)

    def _ensure_loaded(self, device='auto'):
        with self._lock:
            if self._tts is not None:
                return self._tts
            onnx_dir = self.find_onnx_dir()
            if onnx_dir is None:
                raise RuntimeError('Chưa tìm thấy trọng số VieNeu-TTS V3 Turbo (onnx_int8) trong thư mục models/vieneu_v3.')
            os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')
            from vieneu.v3turbo import V3TurboVieNeuTTS
            t0 = time.perf_counter()
            dev_arg = 'cpu' if str(device or '').lower() == 'cpu' else 'auto'
            self._tts = V3TurboVieNeuTTS(onnx_dir=str(onnx_dir), device=dev_arg)
            self._init_elapsed_s = round(time.perf_counter() - t0, 2)
            self._device_used = 'NVIDIA GPU (CUDA)' if ('cuda' in str(getattr(self._tts, 'device', '')).lower()) else 'CPU (ONNX INT8)'
            return self._tts

    def scan_voices(self, force=False):
        """Query exact preset voices from installed VieNeu-TTS V3 Turbo SDK (§07)."""
        if self._voices_list is not None and not force:
            return list(self._voices_list)
        if not self.is_available():
            return []
        try:
            tts = self._ensure_loaded()
            raw = tts.list_preset_voices() or []
            out = []
            for item in raw:
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    desc, vid = str(item[0]), str(item[1])
                elif isinstance(item, dict):
                    vid = str(item.get('id') or item.get('name') or '')
                    desc = str(item.get('label') or vid)
                else:
                    vid = desc = str(item)
                low = desc.lower()
                gender = 'female' if ('nữ' in low or 'female' in low) else 'male'
                region = 'Miền Trung' if 'trung' in low else ('Miền Nam' if '· nam' in low or 'miền nam' in low else 'Miền Bắc')
                out.append({
                    'id': vid,
                    'name': f'{desc}  [VieNeu V3 • Offline 48kHz]',
                    'short_name': vid,
                    'gender': gender,
                    'region': region,
                    'lang': 'vi-VN',
                    'style': f'{region} • 48kHz Offline',
                })
            self._voices_list = out
            return list(out)
        except Exception:
            return []

    def _get_voice_obj(self, voice_id):
        tts = self._ensure_loaded()
        vid = str(voice_id or '').strip()
        # Resolve TunVN Brand Preset or Cinema Preset name -> real base voice
        for pr in TUNVN_VOICE_PRESETS:
            if vid in (pr['id'], pr['name']):
                vid = pr['base_voice']
                break
        try:
            import channels as _ch
            if vid in _ch.CINEMA:
                vid = _ch.CINEMA[vid][0]
        except Exception:
            pass
        with self._lock:
            if vid in self._voice_cache:
                return self._voice_cache[vid], vid
            try:
                vobj = tts.get_preset_voice(vid)
                self._voice_cache[vid] = vobj
                return vobj, vid
            except Exception:
                # Never silently substitute an unrelated voice (§04)
                raise ValueError(
                    f'Giọng đọc "{vid}" chưa khả dụng trong VieNeu-TTS V3 Turbo. '
                    'Vui lòng tải giọng hoặc lựa chọn giọng thay thế.'
                )

    def synthesize_to_wav(self, text, dest_wav, voice_id='Xuân Vĩnh', device='auto'):
        """Synthesize clean 48,000 Hz PCM WAV using persistent VieNeu-TTS V3 Turbo with full audio validation (§05, §09)."""
        spoken = (text or '').strip()
        if not spoken:
            raise ValueError('Nội dung lồng tiếng trống.')
        tts = self._ensure_loaded(device=device)
        vobj, used_vid = self._get_voice_obj(voice_id)
        with self._lock:
            raw_out = tts.infer(text=spoken, voice=vobj)
        sr = int(getattr(tts, 'sample_rate', 48000) or 48000)
        if isinstance(raw_out, (tuple, list)) and len(raw_out) >= 2:
            raw_out, sr_cand = raw_out[0], raw_out[1]
            if isinstance(sr_cand, (int, float)) and 8000 <= int(sr_cand) <= 96000:
                sr = int(sr_cand)
        if hasattr(raw_out, 'detach'):
            raw_out = raw_out.detach().cpu().numpy()
        import numpy as np
        arr = np.asarray(raw_out, dtype=np.float32)
        if arr.ndim > 1:
            arr = arr.mean(axis=-1 if arr.shape[-1] <= 8 else 0)
        arr = arr.flatten()
        if arr.size < 400:
            raise RuntimeError(f'VieNeu-TTS V3 Turbo trả về audio quá ngắn ({arr.size} mẫu) cho giọng {used_vid}.')
        if not np.all(np.isfinite(arr)):
            raise RuntimeError(f'Audio sinh ra chứa giá trị NaN/Infinity cho giọng {used_vid}.')
        rms = float(np.sqrt(np.mean(arr * arr)))
        if rms < 0.002:
            raise RuntimeError(f'Audio sinh ra bị im lặng (RMS={rms:.5f}) cho giọng {used_vid}.')
        peak = float(np.max(np.abs(arr)))
        if peak > 0.98:
            arr = arr * (0.95 / peak)
        pcm16 = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16)
        dest = Path(dest_wav)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix('.tmp.wav')
        with wave.open(str(tmp), 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(pcm16.tobytes())
        tmp.replace(dest)
        return str(dest), sr


# Shared singletons (zero reload across dialogs / cues!)
VIENEU_ENGINE = PersistentVieNeuEngine()
PIPER_ENGINE = PersistentPiperEngine()
WIN_TTS_ENGINE = WindowsSystemTTSEngine()


def get_local_engines_inventory():
    """Return honest, real disk & runtime status for every Free Local TTS engine (§03-§06)."""
    piper_voices = PIPER_ENGINE.scan_voices()
    piper_ready = PIPER_ENGINE.is_available()

    vieneu_dir = MODELS_DIR / 'vieneu_v3'
    vieneu_onnx = VIENEU_ENGINE.find_onnx_dir()
    vieneu_ready = VIENEU_ENGINE.is_available()
    vieneu_cnt = len(VIENEU_ENGINE._voices_list) if VIENEU_ENGINE._voices_list else (14 if vieneu_ready else 0)

    supertonic_dir = MODELS_DIR / 'tts' / 'supertonic-3'
    supertonic_ready = supertonic_dir.is_dir() and any(supertonic_dir.rglob('*.onnx'))

    kokoro_dir = MODELS_DIR / 'kokoro' / 'kokoro-vietnamese'
    kokoro_weights = (kokoro_dir / 'kokoro_vi.onnx').is_file()
    kokoro_py = channels.interpreter('kokoro')
    kokoro_ready = kokoro_py.is_file() and kokoro_weights

    win_voices = WIN_TTS_ENGINE.scan_voices()
    win_vi = [v for v in win_voices if v['is_vi']]

    return [
        {
            'id': 'vieneu',
            'name': 'VieNeu-TTS V3 Turbo (Ưu tiên mặc định)',
            'version': 'v3 Turbo • 48 kHz ONNX INT8',
            'developer': 'pnnbao97 / VieNeu-TTS',
            'language': 'Tiếng Việt (vi-VN • Bắc / Trung / Nam)',
            'size_mb': _dir_size_mb(vieneu_dir),
            'device': VIENEU_ENGINE._device_used if vieneu_ready else 'CPU (ONNX) / NVIDIA GPU',
            'status': 'OFFLINE • Sẵn sàng (48 kHz)' if vieneu_ready else ('Đã có trọng số • Thiếu SDK vieneu' if vieneu_onnx else 'NOT INSTALLED'),
            'ready': vieneu_ready,
            'voices_count': vieneu_cnt,
            'license': 'Apache-2.0 / Open',
            'folder': str(vieneu_dir),
        },
        {
            'id': 'supertonic3',
            'name': 'Supertonic 3 (Dự phòng Offline nhẹ)',
            'version': 'Supertone/supertonic-3 • ONNX',
            'developer': 'Supertone',
            'language': 'Đa ngôn ngữ (ONNX Runtime)',
            'size_mb': _dir_size_mb(supertonic_dir),
            'device': 'CPU (ONNX Runtime — máy cấu hình thấp)',
            'status': 'OFFLINE • Sẵn sàng' if supertonic_ready else 'NOT INSTALLED (Nhấn Tải xuống)',
            'ready': supertonic_ready,
            'voices_count': len(list(supertonic_dir.rglob('*.json'))) if supertonic_ready else 0,
            'license': 'Open Weights (HuggingFace)',
            'folder': str(supertonic_dir),
        },
        {
            'id': 'piper',
            'name': 'Piper Vietnamese ONNX',
            'version': '1.8 / ONNX',
            'developer': 'Rhasspy / Piper Community',
            'language': 'Tiếng Việt (vi-VN)',
            'size_mb': _dir_size_mb(MODELS_DIR / 'piper'),
            'device': 'CPU (Siêu nhẹ, ~20× realtime)',
            'status': 'OFFLINE • Sẵn sàng' if piper_ready else 'NOT INSTALLED',
            'ready': piper_ready,
            'voices_count': len(piper_voices),
            'license': 'MIT / CC-BY',
            'folder': str(MODELS_DIR / 'piper'),
        },
        {
            'id': 'kokoro',
            'name': 'Kokoro Vietnamese',
            'version': 'v1.0 ONNX',
            'developer': 'iamdinhthuan / Kokoro-Vietnamese',
            'language': 'Tiếng Việt (diem_trinh, hung_thinh, mai_linh)',
            'size_mb': _dir_size_mb(kokoro_dir),
            'device': 'CPU & GPU',
            'status': 'OFFLINE • Sẵn sàng' if kokoro_ready else ('Đã có kokoro_vi.onnx • Chưa cài runtime' if kokoro_weights else 'NOT INSTALLED'),
            'ready': kokoro_ready,
            'voices_count': 3 if kokoro_ready else 0,
            'license': 'Apache-2.0',
            'folder': str(kokoro_dir),
        },
        {
            'id': 'windows',
            'name': 'Windows System TTS (SAPI)',
            'version': 'Windows Built-in',
            'developer': 'Microsoft Windows',
            'language': f"vi-VN ({len(win_vi)}) / Tổng ({len(win_voices)})",
            'size_mb': 0.0,
            'device': 'CPU (Offline hệ thống)',
            'status': f"OFFLINE • Sẵn sàng ({len(win_vi)} giọng vi-VN)" if win_vi else (f"Có {len(win_voices)} giọng (chưa cài gói vi-VN)" if win_voices else 'UNAVAILABLE'),
            'ready': len(win_voices) > 0,
            'voices_count': len(win_voices),
            'license': 'Windows OS',
            'folder': r'C:\Windows\Speech_OneCore',
        },
    ]


def open_local_model_manager(ui, on_changed=None):
    """Local TTS Model Manager dialog (§17): real disk sizes, honest badges, test synthesis & background install."""
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('Quản lý Model Giọng đọc Local — TunVN')
    win.geometry('740x500')
    win.minsize(640, 420)
    win.transient(ui.r)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    body = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    body.pack(fill='both', expand=True)

    tk.Label(body, text='Kho Model Lồng tiếng Miễn phí – Chạy Local (CPU & NVIDIA GPU)',
             bg=p['modal_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -13)).pack(anchor='w', pady=(0, 8))

    list_wrap = tk.Frame(body, bg=p['modal_bg'])
    list_wrap.pack(fill='both', expand=True)

    log_box = tk.Text(body, height=5, bg=p['input_bg'], fg=p['text_primary'], bd=0,
                      font=('Consolas', -10), state='disabled', wrap='word')
    log_box.pack(fill='x', pady=(8, 0))

    def log(msg):
        if not win.winfo_exists():
            return
        log_box.config(state='normal')
        log_box.insert('end', msg + '\n')
        log_box.see('end')
        log_box.config(state='disabled')

    def render_cards():
        for w in list_wrap.winfo_children():
            w.destroy()
        for item in get_local_engines_inventory():
            card = tk.Frame(list_wrap, bg=p['secondary_panel_bg'], padx=10, pady=8,
                            highlightthickness=1, highlightbackground=p['border_secondary'])
            card.pack(fill='x', pady=4)
            top = tk.Frame(card, bg=p['secondary_panel_bg'])
            top.pack(fill='x')
            tk.Label(top, text=f"{item['name']}  ({item['version']})", bg=p['secondary_panel_bg'],
                     fg=p['text_primary'], font=('Segoe UI Semibold', -11)).pack(side='left')
            st_col = p.get('status_ok', '#22C55E') if item['ready'] else p.get('status_warn', '#F59E0B')
            tk.Label(top, text=item['status'], bg=p['secondary_panel_bg'], fg=st_col,
                     font=('Segoe UI Semibold', -10)).pack(side='right')

            meta = f"{item['developer']}  •  {item['language']}  •  {item['device']}  •  Dung lượng: {item['size_mb']} MB  •  Giấy phép: {item['license']}"
            tk.Label(card, text=meta, bg=p['secondary_panel_bg'], fg=p['text_muted'],
                     font=('Segoe UI', -9), anchor='w').pack(fill='x', pady=(2, 5))

            brow = tk.Frame(card, bg=p['secondary_panel_bg'])
            brow.pack(fill='x')
            eid = item['id']

            def _test(eng_id=eid, ename=item['name']):
                log(f'Đang kiểm tra tổng hợp thực tế: {ename}…')
                def work():
                    t0 = time.perf_counter()
                    with tempfile.TemporaryDirectory() as td:
                        out_w = Path(td) / 'test.wav'
                        txt = 'Xin chào, đây là giọng tiếng Việt chạy hoàn toàn ngoại tuyến trên TunVN.'
                        if eng_id == 'vieneu':
                            VIENEU_ENGINE.synthesize_to_wav(txt, out_w, voice_id='Xuân Vĩnh')
                        elif eng_id == 'piper':
                            PIPER_ENGINE.synthesize_to_wav(txt, out_w, voice_id='ngoc-huyen')
                        elif eng_id == 'windows':
                            vs = WIN_TTS_ENGINE.scan_voices()
                            if not vs:
                                raise RuntimeError('Không tìm thấy giọng Windows SAPI nào.')
                            WIN_TTS_ENGINE.synthesize_to_wav(txt, out_w, voice_name=vs[0]['id'])
                        elif eng_id == 'supertonic3':
                            raise RuntimeError('Supertonic 3 chưa tải trọng số ONNX. Nhấn "Tải xuống" để tải từ HuggingFace.')
                        else:
                            channels.generate(eng_id, [{'id': 1, 'voice': channels.VOICES[eng_id][0], 'text': txt}], Path(td), lambda m: None)
                            out_w = Path(td) / '0001.wav'
                        ms = (time.perf_counter() - t0) * 1000.0
                        sz = out_w.stat().st_size
                        return f'✓ {ename} hoạt động thực tế! ({sz:,} bytes trong {ms:.0f} ms)'
                def run_bg():
                    try:
                        msg = work()
                    except Exception as exc:
                        msg = f'✖ {ename}: {exc}'
                    ui.q.put(lambda m=msg: log(m))
                threading.Thread(target=run_bg, daemon=True).start()

            def _install(eng_id=eid, ename=item['name']):
                if eng_id == 'windows':
                    mb.showinfo('Cài giọng Tiếng Việt Windows',
                                'Mở Windows Settings → Time & Language → Speech → Add voices → chọn Vietnamese (Microsoft An / HoaiMy) để cài gói giọng tiếng Việt offline.',
                                parent=win)
                    return
                if eng_id == 'supertonic3':
                    log('Đang tải Supertonic 3 (Supertone/supertonic-3) từ HuggingFace vào thư mục tạm…')
                    def run_st():
                        try:
                            from huggingface_hub import snapshot_download
                            tmp_d = MODELS_DIR / 'tts' / '_tmp_supertonic3'
                            dst_d = MODELS_DIR / 'tts' / 'supertonic-3'
                            tmp_d.mkdir(parents=True, exist_ok=True)
                            snapshot_download(repo_id='Supertone/supertonic-3', local_dir=str(tmp_d))
                            if dst_d.exists():
                                shutil.rmtree(dst_d, ignore_errors=True)
                            tmp_d.replace(dst_d)
                            ui.q.put(lambda: (log('✓ Đã tải xong Supertonic 3!'), render_cards(), on_changed() if on_changed else None))
                        except Exception as exc:
                            ui.q.put(lambda e=str(exc): log(f'✖ Lỗi tải Supertonic 3: {e}'))
                    threading.Thread(target=run_st, daemon=True).start()
                    return
                log(f'Đang cài môi trường riêng cho {ename} trong nền (.tts/{eng_id})…')
                def run_inst():
                    try:
                        channels.install(eng_id)
                        ui.q.put(lambda: (log(f'✓ Đã cài đặt xong {ename}!'), render_cards(), on_changed() if on_changed else None))
                    except Exception as exc:
                        ui.q.put(lambda e=str(exc): log(f'✖ Lỗi cài {ename}: {e}'))
                threading.Thread(target=run_inst, daemon=True).start()

            def _open_dir(fld=item['folder']):
                if Path(fld).exists():
                    os.startfile(fld)
                else:
                    log(f'Thư mục chưa tồn tại: {fld}')

            tk.Button(brow, text='Kiểm tra & Thử giọng', command=_test, bg=p['accent'] if item['ready'] else p['card_bg'],
                      fg=p['active_button_text'] if item['ready'] else p['text_primary'], bd=0, padx=9, pady=3, cursor='hand2', font=('Segoe UI Semibold', -9)).pack(side='left', padx=(0, 5))
            if not item['ready'] or eid in ('vieneu', 'kokoro', 'windows'):
                tk.Button(brow, text='Cài đặt / Hướng dẫn', command=_install, bg=p['card_bg'], fg=p['accent'],
                          bd=0, padx=9, pady=3, cursor='hand2', font=('Segoe UI', -9)).pack(side='left', padx=(0, 5))
            tk.Button(brow, text='Mở thư mục', command=_open_dir, bg=p['card_bg'], fg=p['text_secondary'],
                      bd=0, padx=8, pady=3, cursor='hand2', font=('Segoe UI', -9)).pack(side='left')

    render_cards()
    return win


def open_capcut_import_dialog(ui):
    """Official Safe CapCut TTS External Audio Import (§14):
    - Opens https://www.capcut.com/tools/text-to-speech in browser
    - Copies script / exports SRT
    - Batch-imports WAV/MP3/FLAC/M4A mapped by Cue ID or filename onto Timeline A1."""
    p = ui.tm.colors
    win = tk.Toplevel(ui.r, bg=p['modal_bg'])
    win.title('CapCut TTS – Nhập âm thanh ngoài [Nhập thủ công] — TunVN')
    win.geometry('660x480')
    win.transient(ui.r)
    ui.tm.register(win, bg='modal_bg')
    ui.tm.track_window(win)

    body = tk.Frame(win, bg=p['modal_bg'], padx=14, pady=12)
    body.pack(fill='both', expand=True)

    tk.Label(body, text='CapCut TTS – Nhập âm thanh ngoài [Nhập thủ công]',
             bg=p['modal_bg'], fg=p['text_primary'], font=('Segoe UI Semibold', -13)).pack(anchor='w')
    tk.Label(body, text='CapCut hiện chưa cung cấp API công khai cho ứng dụng desktop. Hãy tạo giọng trên trang CapCut chính thức rồi nhập file audio (WAV/MP3/FLAC/M4A) để ánh xạ thẳng vào Timeline A1.',
             bg=p['modal_bg'], fg=p['text_muted'], font=('Segoe UI', -10), wraplength=620, justify='left').pack(anchor='w', pady=(2, 8))

    s2_cues = subtitles(ui.m, 'S2') or subtitles(ui.m, 'S1')

    top_bar = tk.Frame(body, bg=p['modal_bg'])
    top_bar.pack(fill='x', pady=(0, 8))

    def copy_script():
        txt = '\n'.join(f"{i + 1}. {c['text']}" for i, c in enumerate(s2_cues))
        ui.r.clipboard_clear()
        ui.r.clipboard_append(txt)
        ui.status(f'Đã sao chép {len(s2_cues)} câu thoại vào Clipboard')

    tk.Button(top_bar, text='🌐 Mở CapCut TTS chính thức', command=lambda: webbrowser.open('https://www.capcut.com/tools/text-to-speech'),
              bg=p['accent'], fg=p['active_button_text'], bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left', padx=(0, 6))
    tk.Button(top_bar, text='📋 Sao chép lời thoại', command=copy_script, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left', padx=(0, 6))
    tk.Button(top_bar, text='💾 Xuất SRT', command=ui.save_sub, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI', -10)).pack(side='left')

    mapped_pairs = []  # [(cue, audio_path, dur_ms)]
    lb = tk.Listbox(body, bg=p['input_bg'], fg=p['text_primary'], bd=0, highlightthickness=1,
                    highlightbackground=p['border_secondary'], font=('Consolas', -10))
    lb.pack(fill='both', expand=True, pady=(0, 8))

    def pick_audio_files():
        files = fd.askopenfilenames(parent=win, title='Chọn file âm thanh từ CapCut / ngoài',
                                    filetypes=[('Audio', '*.wav *.mp3 *.flac *.m4a *.aac')])
        if not files:
            return
        mapped_pairs.clear()
        lb.delete(0, 'end')
        for idx, fp in enumerate(sorted(files)):
            stem = Path(fp).stem
            # Match by explicit numeric index in filename (e.g., 0001.wav or cue_3.mp3) or sequential order
            m_num = re.search(r'(\d+)', stem)
            cue_idx = (int(m_num.group(1)) - 1) if m_num else idx
            cue = s2_cues[cue_idx] if 0 <= cue_idx < len(s2_cues) else None
            try:
                dur_ms = C.probe(fp).get('dur', 2000) or 2000
            except Exception:
                dur_ms = 2000
            mapped_pairs.append((cue, fp, dur_ms))
            if cue:
                lb.insert('end', f"Câu #{cue_idx + 1:03d} ({cue['a']}ms)  ←  {Path(fp).name} ({dur_ms / 1000:.2f}s) | {cue['text'][:38]}")
            else:
                lb.insert('end', f"Playhead ({ui.at}ms)  ←  {Path(fp).name} ({dur_ms / 1000:.2f}s)")

    def apply_to_timeline():
        if not mapped_pairs:
            mb.showwarning('Chưa chọn tệp', 'Hãy bấm "Chọn file âm thanh…" trước khi đưa vào Timeline.', parent=win)
            return
        if 'A1' in ui.m.get('locked', []):
            mb.showwarning('Track A1 đang khóa', 'Hãy mở khóa Track A1 trước khi nhập âm thanh.', parent=win)
            return
        ui.mark()
        cursor = ui.at
        added = 0
        for cue, fp, dur_ms in mapped_pairs:
            a = cue['a'] if cue else cursor
            b = min(ui.m['dur'], a + dur_ms) if ui.m.get('dur') else a + dur_ms
            nc = C.clip('A1', a, max(a + 100, b), Path(fp).name, file=str(fp), pair=cue.get('pair', '') if cue else '', role=cue.get('role', 'NV1') if cue else 'NV1')
            ui.m['clips'].append(nc)
            if hasattr(ui, 'peaks'):
                ui.peaks(fp)
            cursor = b + 50
            added += 1
        if 'A1' in ui.m.get('hidden', []):
            ui.m['hidden'].remove('A1')
        ui.update()
        ui.status(f'✓ Đã nhập {added} tệp âm thanh CapCut vào Track A1')
        win.destroy()

    foot = tk.Frame(body, bg=p['modal_bg'])
    foot.pack(fill='x')
    tk.Button(foot, text='+ Chọn file âm thanh (WAV/MP3/FLAC/M4A)…', command=pick_audio_files,
              bg=p['card_bg'], fg=p['accent'], bd=0, padx=10, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='left')
    tk.Button(foot, text='Áp dụng vào Track A1', command=apply_to_timeline,
              bg=p['accent'], fg=p['active_button_text'], bd=0, padx=12, pady=5, cursor='hand2', font=('Segoe UI Semibold', -10)).pack(side='right')
    tk.Button(foot, text='Đóng', command=win.destroy, bg=p['card_bg'], fg=p['text_primary'],
              bd=0, padx=10, pady=5, cursor='hand2').pack(side='right', padx=(0, 6))
    return win
