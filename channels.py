"""TunVN • Isolated Local TTS Backends (KorvaTTS, Kokoro Vietnamese, VieNeu-TTS v3, Piper).
Each backend runs in its own isolated venv under .tts/<backend>/ to prevent PyTorch / ONNX / CUDA conflicts.
Model is loaded ONCE per voice per batch (never respawned per cue), returning per-cue worker_errors.json."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv
import wave

ROOT = Path(sys.executable if getattr(sys, 'frozen', False) else __file__).resolve().parent
MODELS = ROOT / 'models'

# Verified 1-to-1 Cinema Voice Presets mapped strictly to REAL VieNeu-TTS V3 Turbo 48kHz voices (§04, §07)
CINEMA = {
    # speaker (verified in V3TurboVieNeuTTS), pitch (semitones), pace, warmth (dB)
    'Tào Tháo · Trầm uy quyền': ('Minh Đức', -1.2, 0.94, 2.0),
    'Quân sư · Điềm tĩnh': ('Thanh Bình', -0.5, 0.96, 1.2),
    'Tướng quân · Dứt khoát': ('Phạm Tuyên', -0.7, 1.02, 1.5),
    'Nam kể chuyện · Ấm sâu': ('Thái Sơn', -0.6, 0.95, 2.2),
    'Nam trẻ · Dịu dàng': ('Xuân Vĩnh', 0, 0.98, 1.3),
    'Nữ kể chuyện · Ấm áp': ('Ngọc Linh', -0.3, 0.96, 1.6),
    'Nữ cổ trang · Trầm tĩnh': ('Thục Đoan', -0.5, 0.94, 1.4),
    'Nữ trẻ · Hoạt ngôn': ('Trúc Ly', 0, 1.06, 0.8),
}

VOICES = {
    'korva': [
        'hoang_nam', 'khanh_vy', 'gia_bao', 'huu_dat', 'quang_huy',
        'thanh_phong', 'bao_kim', 'ngoc_huyen', 'phuong_linh', 'quynh_nhu',
    ],
    'piper': ['vi_VN-vais1000-medium', 'vi_VN-vivos-x_low'],
    'kokoro': ['diem_trinh', 'hung_thinh', 'mai_linh'],
    'vieneu': ['Minh Đức', 'Phạm Tuyên', 'Thái Sơn', 'Xuân Vĩnh', 'Thanh Bình', 'Ngọc Linh', 'Mai Anh', 'Trúc Ly', 'Thục Đoan'],
    'v3turbo': list(CINEMA),
}

PACKAGES = {
    'korva': ['korvatts'],
    'piper': ['piper-tts>=1.4,<2'],
    'kokoro': ['git+https://github.com/iamdinhthuan/Kokoro-Vietnamese.git', 'soundfile'],
    'vieneu': ['vieneu'],
    'v3turbo': ['vieneu'],
}

BACKEND_LABELS = {
    'v3turbo': 'VieNeu v3 Turbo • Giọng Phim (8 vai điện ảnh)',
    'korva': 'KorvaTTS (Local • Hoàng Nam / Khánh Vy)',
    'vieneu': 'VieNeu-TTS v3 Turbo (Local ONNX 48kHz)',
    'kokoro': 'Kokoro Vietnamese (Local)',
    'piper': 'Piper TTS (Local ONNX)',
}


def _find_host_python() -> str:
    """Resolve a real python.exe for creating isolated .tts/<k> venvs (NEVER TunVN.exe when frozen!)."""
    if not getattr(sys, 'frozen', False) and Path(sys.executable).name.lower().startswith('python'):
        return sys.executable
    cands = [
        ROOT / '.venv' / 'Scripts' / 'python.exe',
        ROOT.parent / '.venv' / 'Scripts' / 'python.exe',
        ROOT / 'runtime' / 'subremover' / 'Scripts' / 'python.exe',
        ROOT.parent / 'runtime' / 'subremover' / 'Scripts' / 'python.exe',
    ]
    for c in cands:
        if c.is_file():
            return str(c)
    w = shutil.which('python') or shutil.which('python3')
    if w and not Path(w).name.lower().startswith('tunvn'):
        return w
    raise RuntimeError('Không tìm thấy Python 3.11 hợp lệ để tạo môi trường giọng đọc độc lập.')


def _tts_env_dir(k) -> Path:
    """Locate existing .tts/<k> across app root, parent workspace, or %LOCALAPPDATA%/TunVN/tts."""
    local_base = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'TunVN' / 'tts' / k
    for base in (ROOT / '.tts' / k, ROOT.parent / '.tts' / k, local_base):
        py = base / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if py.is_file():
            return base
    return local_base if getattr(sys, 'frozen', False) else (ROOT / '.tts' / k)


def _venv_has_module(k) -> Path | None:
    """Return host `.venv` python if `piper` / `vieneu` / `v3turbo` is installed directly in TunVN's main `.venv`."""
    pkg_map = {'piper': 'piper', 'vieneu': 'vieneu', 'v3turbo': 'vieneu'}
    mod = pkg_map.get(k)
    if not mod:
        return None
    for base in (ROOT, ROOT.parent):
        py = base / '.venv' / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        sp = base / '.venv' / ('Lib/site-packages' if os.name == 'nt' else 'lib')
        if py.is_file() and (sp / mod).is_dir():
            return py
    if not getattr(sys, 'frozen', False):
        import importlib.util
        if importlib.util.find_spec(mod) is not None:
            return Path(sys.executable)
    return None


def interpreter(k):
    if k not in VOICES:
        raise ValueError(f'Backend không hỗ trợ: {k}')
    iso = _tts_env_dir(k) / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if iso.is_file():
        return iso
    host_py = _venv_has_module(k)
    if host_py is not None:
        return host_py
    return iso


def is_installed(k):
    if k not in VOICES:
        return False
    return interpreter(k).is_file()


def env_size_mb(k):
    d = _tts_env_dir(k)
    if not d.is_dir():
        if k == 'piper':
            pdir = MODELS / 'piper'
            if pdir.is_dir():
                return round(sum(p.stat().st_size for p in pdir.glob('*.onnx') if p.is_file()) / (1024 * 1024), 1)
        if k in ('vieneu', 'v3turbo'):
            vdir = MODELS / 'vieneu_v3'
            if vdir.is_dir():
                return round(sum(p.stat().st_size for p in vdir.rglob('*') if p.is_file()) / (1024 * 1024), 1)
        return 0.0
    total = 0
    for p in d.rglob('*'):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return round(total / (1024 * 1024), 1)


def backend_status(k):
    """Return honest status dict: installed, status_text, size_mb, voices."""
    if k not in VOICES:
        return {'installed': False, 'status': 'Lỗi model', 'size_mb': 0.0, 'voices': []}
    py = interpreter(k)
    if not py.is_file():
        return {'installed': False, 'status': 'Chưa cài đặt', 'size_mb': 0.0, 'voices': list(VOICES[k])}
    return {'installed': True, 'status': 'Sẵn sàng', 'size_mb': env_size_mb(k), 'voices': list(VOICES[k])}


def install(k, on_log=None):
    """Install backend into isolated .tts/<k>/ venv (works identically in Python AND frozen TunVN.exe!)."""
    py = interpreter(k)
    env_dir = _tts_env_dir(k)
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    if not py.is_file():
        if on_log:
            on_log(f'Đang tạo môi trường độc lập cho {k}…')
        env_dir.parent.mkdir(parents=True, exist_ok=True)
        host_py = _find_host_python()
        subprocess.run([host_py, '-m', 'venv', str(env_dir)], check=True, creationflags=flags, timeout=180)
        py = env_dir / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if on_log:
        on_log(f'Đang cài đặt gói {", ".join(PACKAGES[k])}…')
    proc = subprocess.Popen(
        [str(py), '-m', 'pip', 'install', *PACKAGES[k]],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
        creationflags=flags,
    )
    tail = []
    for line in proc.stdout:
        s = line.strip()
        if s:
            tail.append(s)
            if len(tail) > 12:
                tail.pop(0)
            if on_log:
                on_log(s[:140])
    if proc.wait() != 0:
        raise RuntimeError(f'Cài đặt {k} thất bại: ' + ' | '.join(tail[-3:]))
    if k == 'piper':
        MODELS.mkdir(exist_ok=True)
        for v in VOICES[k]:
            subprocess.run(
                [str(py), '-m', 'piper.download_voices', '--download-dir', str(MODELS), v],
                check=True, creationflags=flags,
            )


def uninstall(k):
    """Safely remove isolated backend environment .tts/<k>/."""
    if k not in VOICES:
        return False
    env_dir = ROOT / '.tts' / k
    if env_dir.is_dir():
        shutil.rmtree(env_dir, ignore_errors=True)
        return True
    return False


def build(k, v):
    """Instantiate model ONCE per voice inside the isolated worker process."""
    if k == 'korva':
        from korvatts import TTS
        model = TTS()

        def say(text, path):
            wav, _ = model.synthesize(text, voice=v, lang='vi', total_steps=32)
            model.save_audio(wav, str(path))

        return say
    if k == 'piper':
        from piper import PiperVoice
        onnx_p = next(
            (cand for cand in (MODELS / 'piper' / (v + '.onnx'), MODELS / 'tts' / 'piper' / (v + '.onnx'), MODELS / (v + '.onnx')) if cand.is_file()),
            MODELS / (v + '.onnx'),
        )
        model = PiperVoice.load(str(onnx_p))

        def say(text, path):
            with wave.open(str(path), 'wb') as f:
                model.synthesize_wav(text, f)

        return say
    if k == 'kokoro':
        from kokoro_vietnamese import KokoroVietnamese
        import soundfile as sf
        model = KokoroVietnamese(device='cpu', voice=v)

        def say(text, path):
            audio, _ = model.synthesize(text)
            sf.write(str(path), audio, 24000)

        return say
    if k == 'vieneu':
        from vieneu import Vieneu
        model = Vieneu(backend='onnx')

        def say(text, path):
            model.save(model.infer(text, voice=v), str(path))

        return say
    raise ValueError(f'Backend không hỗ trợ: {k}')


def cinema_audio(source, dest, preset):
    """Apply 48 kHz FFmpeg cinema voice mastering (pitch, pace, 195Hz warmth EQ, limiter)."""
    _, semitones, pace, gain = CINEMA[preset]
    ratio = 2 ** (semitones / 12)
    rate = round(48000 * ratio)
    chain = (
        f'aresample=48000,asetrate={rate},aresample=48000,atempo={pace / ratio:.6f},'
        f'equalizer=f=195:t=q:w=0.85:g={gain},alimiter=limit=0.93:level=0:latency=1'
    )
    subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(source),
         '-af', chain, '-ac', '1', '-c:a', 'pcm_s16le', str(dest)],
        check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    )
    with wave.open(str(dest), 'rb') as w:
        if not w.getnframes():
            raise ValueError('Âm thanh trống')


def cinema_worker(jobs, folder):
    """Batch worker for v3turbo Giọng Phim channel using VieNeu() + FFmpeg cinema mastering."""
    if not shutil.which('ffmpeg'):
        raise RuntimeError('Cần cài FFmpeg và thêm vào PATH.')
    from vieneu import Vieneu
    model = Vieneu()
    catalog = list(model.list_preset_voices())
    speakers = {}
    for preset in dict.fromkeys(j['voice'] for j in jobs):
        speaker = CINEMA[preset][0]
        hits = [vid for label, vid in catalog if speaker.casefold() in (str(label) + ' ' + str(vid)).casefold()]
        if len(hits) != 1:
            raise ValueError(f'Không xác định được giọng {speaker}. Hãy thử cấu hình khác hoặc kiểm tra phiên bản VieNeu.')
        speakers[preset] = speaker
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for j in jobs:
            i = int(j['id'])
            print('DM_TTS', i, flush=True)
            raw = Path(tmp) / f'{i}.wav'
            audio = model.infer(j['text'], voice=speakers[j['voice']])
            model.save(audio, str(raw))
            cinema_audio(raw, folder / f'{i:04}.wav', j['voice'])


def worker(k, folder):
    """Batch worker: loads model ONCE per voice, synthesizes all queued cues, records per-cue errors."""
    jobs = json.loads((folder / 'jobs.json').read_text(encoding='utf8'))
    if k == 'v3turbo':
        cinema_worker(jobs, folder)
        (folder / 'worker_errors.json').write_text('{}', encoding='utf8')
        return
    errors = {}
    for v in dict.fromkeys(j['voice'] for j in jobs):
        group = [x for x in jobs if x['voice'] == v]
        try:
            say = build(k, v)
        except Exception as exc:
            for j in group:
                errors[str(j['id'])] = f'MODEL_LOAD_FAILED: Nạp giọng {v}: {exc}'[:450]
            continue
        for j in group:
            i = int(j['id'])
            target = folder / f'{i:04}.wav'
            tmp = folder / f'{i:04}.tmp.wav'
            try:
                say(j['text'], tmp)
                tmp.replace(target)
            except Exception as exc:
                errors[str(i)] = f'{type(exc).__name__}: {exc}'[:450]
                try:
                    tmp.unlink(missing_ok=True)
                except Exception:
                    pass
            print('DM_TTS', i, flush=True)
        del say
    (folder / 'worker_errors.json').write_text(json.dumps(errors, ensure_ascii=False), encoding='utf8')


def generate(k, jobs, folder, log=None, cancel_ev=None):
    """Run a single persistent isolated worker subprocess for a whole batch of cues."""
    py = interpreter(k)
    if not py.is_file():
        raise RuntimeError(f'MODEL_NOT_FOUND: Chưa cài môi trường {k}. Mở Quản lý model để cài đặt.')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'jobs.json').write_text(json.dumps(jobs, ensure_ascii=False), encoding='utf8')
    from collections import deque
    tail = deque(maxlen=10)
    script_path = Path(__file__).resolve()
    with subprocess.Popen(
        [str(py), '-u', str(script_path), 'worker', k, str(folder)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf8', errors='replace',
        env={**os.environ, 'PYTHONUTF8': '1'},
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
    ) as proc:
        for line in proc.stdout:
            if cancel_ev is not None and cancel_ev.is_set():
                proc.terminate()
                break
            if line.startswith('DM_TTS '):
                if log:
                    log(k + ' · câu ' + line.strip().split()[-1])
            else:
                tail.append(line[-200:])
        rc = proc.wait()
        if rc and not (cancel_ev is not None and cancel_ev.is_set()):
            raise RuntimeError(f'WORKER_CRASH: {k} · ' + ''.join(tail)[-850:])
    report = folder / 'worker_errors.json'
    return json.loads(report.read_text(encoding='utf8')) if report.is_file() else {}


if __name__ == '__main__':
    action, k = sys.argv[1:3]
    if action == 'worker':
        worker(k, Path(sys.argv[3]))
    elif action == 'install':
        install(k, on_log=print)
    elif action == 'test':
        with tempfile.TemporaryDirectory() as tmp:
            errs = generate(k, [dict(id=1, voice=VOICES[k][0], text='Xin chào, đây là bản thử giọng tiếng Việt của TunVN.')], Path(tmp), print)
            if errs:
                raise RuntimeError(str(errs))
            dest = ROOT / f'Thu_{k}.wav'
            shutil.copyfile(Path(tmp) / '0001.wav', dest)
            print(dest)
