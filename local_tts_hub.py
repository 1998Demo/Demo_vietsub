"""DM Tun VN • Free Local Vietnamese TTS Hub, Persistent Model Cache, Windows SAPI, CapCut Audio Import & Model Manager.

Provides 100% real, verified local/offline TTS synthesis and honest model status:
1. Piper Vietnamese ONNX (Persistent in-memory PiperVoice cache — loads once, synthesizes 1..500+ cues offline!)
2. VieNeu-TTS v3 Turbo / Nano (Detects real local ONNX/CUDA weights & isolated runtime)
3. Kokoro Vietnamese (Detects real local kokoro_vi.onnx & isolated runtime)
4. Windows System TTS (Real installed SAPI voices via System.Speech — never disguises EN voices as VI)
5. CapCut TTS – Official Safe External Audio Import (Opens capcut.com/tools/text-to-speech, copies/exports script,
   batch-imports WAV/MP3/FLAC/M4A mapped by Cue ID / filename onto Timeline A1 with mapping table)."""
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
            import piper  # noqa: F401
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
    """Real Windows SAPI SpeechSynthesizer (100% Offline, honest language/locale reporting)."""

    def __init__(self):
        self._voices = None

    def scan_voices(self, force=False):
        if self._voices is not None and not force:
            return list(self._voices)
        if sys.platform != 'win32':
            self._voices = []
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
            self._voices = out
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


# Shared singletons (zero reload across dialogs / cues!)
PIPER_ENGINE = PersistentPiperEngine()
WIN_TTS_ENGINE = WindowsSystemTTSEngine()


def get_local_engines_inventory():
    """Return honest, real disk & runtime status for every Free Local TTS engine (§16–§17)."""
    piper_voices = PIPER_ENGINE.scan_voices()
    piper_ready = PIPER_ENGINE.is_available()

    vieneu_dir = MODELS_DIR / 'vieneu_v3'
    vieneu_weights = vieneu_dir.is_dir() and any(vieneu_dir.rglob('*.onnx'))
    vieneu_py = channels.interpreter('vieneu')
    vieneu_ready = vieneu_py.is_file() and vieneu_weights

    kokoro_dir = MODELS_DIR / 'kokoro' / 'kokoro-vietnamese'
    kokoro_weights = (kokoro_dir / 'kokoro_vi.onnx').is_file()
    kokoro_py = channels.interpreter('kokoro')
    kokoro_ready = kokoro_py.is_file() and kokoro_weights

    win_voices = WIN_TTS_ENGINE.scan_voices()
    win_vi = [v for v in win_voices if v['is_vi']]

    return [
        {
            'id': 'piper',
            'name': 'Piper Vietnamese ONNX',
            'version': '1.8 / ONNX',
            'developer': 'Rhasspy / Piper Community',
            'language': 'Tiếng Việt (vi-VN)',
            'size_mb': _dir_size_mb(MODELS_DIR / 'piper'),
            'device': 'CPU (Siêu nhẹ, ~20× realtime)',
            'status': 'Sẵn sàng [Miễn phí Local • Offline]' if piper_ready else 'Chưa cài đặt',
            'ready': piper_ready,
            'voices_count': len(piper_voices),
            'license': 'MIT / CC-BY',
            'folder': str(MODELS_DIR / 'piper'),
        },
        {
            'id': 'vieneu',
            'name': 'VieNeu-TTS v3 Turbo / Nano',
            'version': 'v3 Turbo (ONNX / CUDA)',
            'developer': 'pnnbao97 / VieNeu-TTS',
            'language': 'Tiếng Việt (vi-VN)',
            'size_mb': _dir_size_mb(vieneu_dir),
            'device': 'CPU & NVIDIA GPU (CUDA)',
            'status': 'Sẵn sàng [Miễn phí Local • Offline]' if vieneu_ready else ('Đã có trọng số ONNX • Chưa cài runtime' if vieneu_weights else 'Chưa cài đặt'),
            'ready': vieneu_ready,
            'voices_count': 4 if vieneu_ready else 0,
            'license': 'Apache-2.0 / Open',
            'folder': str(vieneu_dir),
        },
        {
            'id': 'kokoro',
            'name': 'Kokoro Vietnamese',
            'version': 'v1.0 ONNX',
            'developer': 'iamdinhthuan / Kokoro-Vietnamese',
            'language': 'Tiếng Việt (diem_trinh, hung_thinh, mai_linh)',
            'size_mb': _dir_size_mb(kokoro_dir),
            'device': 'CPU & GPU',
            'status': 'Sẵn sàng [Miễn phí Local • Offline]' if kokoro_ready else ('Đã có kokoro_vi.onnx • Chưa cài runtime' if kokoro_weights else 'Chưa cài đặt'),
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
            'status': f"Sẵn sàng ({len(win_vi)} giọng vi-VN)" if win_vi else (f"Có {len(win_voices)} giọng (chưa cài gói vi-VN)" if win_voices else 'Không có giọng'),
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
    win.title('Quản lý Model Giọng đọc Local — DM Tun VN')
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
                        txt = 'Xin chào, đây là giọng tiếng Việt chạy hoàn toàn ngoại tuyến trên DM Tun VN.'
                        if eng_id == 'piper':
                            PIPER_ENGINE.synthesize_to_wav(txt, out_w, voice_id='ngoc-huyen')
                        elif eng_id == 'windows':
                            vs = WIN_TTS_ENGINE.scan_voices()
                            if not vs:
                                raise RuntimeError('Không tìm thấy giọng Windows SAPI nào.')
                            WIN_TTS_ENGINE.synthesize_to_wav(txt, out_w, voice_name=vs[0]['id'])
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
    win.title('CapCut TTS – Nhập âm thanh ngoài [Nhập thủ công] — DM Tun VN')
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
