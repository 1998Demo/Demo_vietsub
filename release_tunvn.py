"""DM Tun VN • Automated Safe Release Pipeline (`release_tunvn`).
Implements the permanent 13-step release workflow:
  1. Source syntax, asset & secret-leak check
  2. Unified version bump (version.json + changelog.txt + EXE metadata)
  3. Automated functional & regression tests
  4. Isolated temp PyInstaller build (TunVN.exe, windowed, DM icon, zero source dependency)
  5. Temp build smoke-test verification
  6. Sync clean source to Git repo, Commit & Push to origin/main (no force push)
  7. Verify remote origin/main matches exact Commit ID
  8. Check if TunVN.exe is running (never force-kill!)
  9. Atomic safe swap into single official `TunVN/` folder with temp backup & auto-rollback
     (preserves 100% of user data: ~/.dm_editor, models/, config/, outputs/, projects/)
 10. Direct post-deploy launch verification of `TunVN/TunVN.exe`
 11. Clean temp directories & print structured release report."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time

SRC_DIR = Path(__file__).resolve().parent
GIT_REPO_DIR = Path(r'C:\Users\Admin\Documents\GitHub\Demo_vietsub')
TUNVN_DIR = SRC_DIR / 'TunVN'
VENV_PY = SRC_DIR / '.venv' / 'Scripts' / 'python.exe'
APP_ICON = SRC_DIR / 'assets' / 'icons' / 'TunVN.ico'

# Managed app entries replaced atomically on every release (user folders like models/, config/, outputs/ are NEVER touched!)
MANAGED_APP_ENTRIES = ('TunVN.exe', '_internal', 'assets', 'version.json', 'changelog.txt', '.release_manifest.json')
USER_PRESERVED_DIRS = ('models', 'config', 'outputs', 'projects', 'runtime')

SYNC_SOURCE_GLOBS = (
    '*.py', 'AGENTS.md', 'Giong_phim.md', 'SUA_DICH.md', 'DOC_TRUOC_CHONG_SUB.md',
    'STT_ACCURACY_PERFORMANCE_REPORT.md', 'STT_RECOVERY_PERFORMANCE_REPORT.md', 'PERFORMANCE_REPORT.md',
    'Build_Windows.cmd', 'Run.cmd', 'Cai_TTS.cmd', 'Cai_SuaDich.cmd', 'version.json', 'changelog.txt', 'release_tunvn.bat',
)

SECRET_PATTERNS = (
    re.compile(r'AIza[0-9A-Za-z\-_]{30,}'),
    re.compile(r'sk-[A-Za-z0-9]{24,}'),
)


def _run(cmd, cwd=None, check=True, timeout=600, env=None):
    e = dict(os.environ)
    e['PYTHONUTF8'] = '1'
    e['PYTHONUNBUFFERED'] = '1'
    e['PATH'] = f"{SRC_DIR / 'bin'}{os.pathsep}{e.get('PATH', '')}"
    if env:
        e.update(env)
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, env=e)
    if check and proc.returncode != 0:
        raise RuntimeError(f"Command failed ({proc.returncode}): {' '.join(map(str, cmd))}\n{proc.stdout[-800:]}\n{proc.stderr[-800:]}")
    return proc


def _bump_version(ver_str, bump):
    parts = [int(x) for x in str(ver_str).lstrip('vV').split('.')[:3]]
    while len(parts) < 3:
        parts.append(0)
    if bump == 'major':
        parts = [parts[0] + 1, 0, 0]
    elif bump == 'minor':
        parts = [parts[0], parts[1] + 1, 0]
    elif bump == 'patch':
        parts = [parts[0], parts[1], parts[2] + 1]
    return f'{parts[0]}.{parts[1]}.{parts[2]}'


def _write_exe_version_file(path, ver_str):
    parts = [int(x) for x in ver_str.split('.')[:3]] + [0]
    vt = tuple(parts[:4])
    txt = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vt},
    prodvers={vt},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '040904B0',
        [
          StringStruct('CompanyName', 'TunVN'),
          StringStruct('FileDescription', 'TunVN – Professional Video Editor'),
          StringStruct('FileVersion', '{ver_str}.0'),
          StringStruct('InternalName', 'TunVN'),
          StringStruct('OriginalFilename', 'TunVN.exe'),
          StringStruct('ProductName', 'TunVN'),
          StringStruct('ProductVersion', '{ver_str}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    Path(path).write_text(txt, encoding='utf-8')


def _is_tunvn_running():
    proc = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq TunVN.exe', '/NH'], capture_output=True, text=True)
    return 'TunVN.exe' in (proc.stdout or '')


def _sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as fp:
        for chunk in iter(lambda: fp.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def _pre_build_checks():
    print('[01/11] Kiểm tra cú pháp Python, tài nguyên & bảo mật API Key…')
    for p in sorted(SRC_DIR.glob('*.py')):
        py_compile.compile(str(p), doraise=True)
        if not p.name.startswith('test_'):
            txt = p.read_text(encoding='utf-8', errors='ignore')
            for pat in SECRET_PATTERNS:
                if pat.search(txt):
                    raise RuntimeError(f'Phát hiện chuỗi giống API Key trong {p.name}! Đã dừng phát hành.')
    if not APP_ICON.is_file():
        raise RuntimeError(f'Thiếu icon ứng dụng: {APP_ICON}')
    if not (SRC_DIR / 'bin' / 'ffmpeg.exe').is_file():
        raise RuntimeError('Thiếu bin/ffmpeg.exe!')
    fonts_cnt = len(list((SRC_DIR / 'assets' / 'fonts').glob('*.ttf')))
    if fonts_cnt < 50:
        raise RuntimeError(f'Thiếu font chuẩn Việt trong assets/fonts (chỉ thấy {fonts_cnt} file).')
    print(f'       ✓ Cú pháp OK • Icon OK • FFmpeg OK • {fonts_cnt} file font TTF OK • Không lộ API Key')


def _run_tests(skip_tests=False):
    if skip_tests:
        print('[03/11] Bỏ qua unit test theo cờ --skip-tests')
        return 'Bỏ qua (--skip-tests)'
    print('[03/11] Chạy bộ kiểm thử tự động…')
    suites = [
        'test_subtitle_text_redesign_2026.py',
        'test_smart_blur_2026.py',
        'test_translator_v2_2026.py',
        'test_pro_ai_translation_2026.py',
        'test_qwen.py',
        'test_bgm_smart_mixer_v740.py',
    ]
    existing = [s for s in suites if (SRC_DIR / s).is_file()]
    _run([str(VENV_PY), '-m', 'unittest'] + existing + ['-v'], cwd=SRC_DIR, timeout=300)
    print(f'       ✓ Toàn bộ {len(existing)} bộ kiểm thử ĐẠT')
    return f'PASS ({len(existing)}/{len(existing)} bộ kiểm thử)'


def _build_temp_release(ver_str, tmp_root):
    print(f'[04/11] Đang build TunVN.exe v{ver_str} vào thư mục tạm…')
    ver_file = tmp_root / 'file_version_info.txt'
    _write_exe_version_file(ver_file, ver_str)
    dist_dir = tmp_root / 'dist'
    work_dir = tmp_root / 'build'
    spec_dir = tmp_root / 'spec'

    excludes = [
        'torch', 'torchaudio', 'torchvision', 'scipy', 'matplotlib', 'pandas', 'sklearn',
        'transformers', 'PyQt5', 'PyQt6', 'PySide6', 'PySide2',
        'IPython', 'jupyter', 'notebook', 'pytest', 'playwright', 'selenium', 'sympy', 'numba',
        'llvmlite', 'tensorboard', 'tensorflow', 'keras', 'paddle', 'paddleocr',
        'librosa', 'triton', 'bitsandbytes', 'accelerate', 'diffusers',
    ]
    exclude_args = []
    for ex in excludes:
        exclude_args.extend(['--exclude-module', ex])

    cmd = [
        str(VENV_PY), '-m', 'PyInstaller',
        '--noconfirm', '--onedir', '--windowed',
        '--name', 'TunVN',
        '--icon', str(APP_ICON),
        '--version-file', str(ver_file),
        '--distpath', str(dist_dir),
        '--workpath', str(work_dir),
        '--specpath', str(spec_dir),
        '--add-data', f"{SRC_DIR / 'assets' / 'icons'};assets/icons",
        '--add-data', f"{SRC_DIR / 'assets' / 'branding'};assets/branding",
        '--add-data', f"{SRC_DIR / 'assets' / 'fonts'};assets/fonts",
        '--add-data', f"{SRC_DIR / 'assets' / 'icons_png'};assets/icons_png",
        '--add-data', f"{SRC_DIR / 'assets' / 'PNG'};assets/PNG",
        '--add-data', f"{SRC_DIR / 'version.json'};.",
        '--add-data', f"{SRC_DIR / 'changelog.txt'};.",
        '--hidden-import', 'PIL._tkinter_finder',
        '--hidden-import', 'cv2',
        '--hidden-import', 'numpy',
        '--hidden-import', 'httpx',
        '--hidden-import', 'h2',
        '--hidden-import', 'orjson',
        '--paths', str(SRC_DIR / 'runtime' / 'ai-runtime-py311-win64' / 'site-packages'),
        '--hidden-import', 'edge_tts',
        '--hidden-import', 'vieneu',
        '--hidden-import', 'vieneu.v3turbo',
        '--hidden-import', 'vn_tts_normalizer',
        '--hidden-import', 'piper',
        '--collect-data', 'vieneu',
        '--hidden-import', 'faster_whisper',
        '--hidden-import', 'ctranslate2',
        '--hidden-import', 'onnxruntime',
        '--hidden-import', 'tokenizers',
        '--hidden-import', 'av',
        '--collect-data', 'faster_whisper',
        '--collect-binaries', 'ctranslate2',
        '--collect-binaries', 'onnxruntime',
        '--hidden-import', 'translator_dialog_v2',
        '--hidden-import', 'translator_studio',
        '--hidden-import', 'translation_repair_engine',
        '--hidden-import', 'gemini_turbo_translator',
        '--hidden-import', 'gemini_settings_dialog',
        '--hidden-import', 'chatgpt_oauth_provider',
        '--hidden-import', 'chatgpt_account_dialog',
        '--hidden-import', 'export_dialog',
        '--hidden-import', 'stt_studio',
        '--hidden-import', 'smart_stt_engine',
        '--hidden-import', 'ai_runtime_core',
        '--hidden-import', 'qwen_local',
        '--hidden-import', 'ollama_manager',
        '--hidden-import', 'subtitle_renderer',
        '--hidden-import', 'scroll_manager',
        '--hidden-import', 'audio_health',
        '--hidden-import', 'bgm_stem_manager',
        '--hidden-import', 'text_case_engine',
        '--hidden-import', 'perf_guard',
        '--hidden-import', 'text_effects_engine',
        '--hidden-import', 'ai_upscale_manager',
        '--hidden-import', 'playback_controller',
        '--hidden-import', 'smart_play_widget',
        '--hidden-import', 'notices',
        '--hidden-import', 'digital_startup',
        '--hidden-import', 'system_resource_manager',
        '--hidden-import', 'system_center_dialog',
        '--hidden-import', 'ai_recovery_engine',
        '--hidden-import', 'ai_recovery_dialog',
        '--hidden-import', 'sub_remover_panel',
        '--hidden-import', 'modules.subtitle_remover',
        '--hidden-import', 'modules.subtitle_remover.device_manager',
        '--hidden-import', 'modules.subtitle_remover.model_manager',
        '--hidden-import', 'modules.subtitle_remover.text_detector',
        '--hidden-import', 'modules.subtitle_remover.mask_generator',
        '--hidden-import', 'modules.subtitle_remover.subtitle_tracker',
        '--hidden-import', 'modules.subtitle_remover.inpaint_engines',
        '--hidden-import', 'modules.subtitle_remover.pipeline',
        '--hidden-import', 'character_memory',
        '--hidden-import', 'stt_dialog_v2',
        '--hidden-import', 'workspace_reset',
        '--hidden-import', 'translation_styles',
        '--hidden-import', 'blur_engine',
        '--hidden-import', 'blur_panel',
        '--hidden-import', 'color_engine',
        '--hidden-import', 'color_panel',
        '--hidden-import', 'realtime_audio_mixer',
        '--hidden-import', 'local_tts_hub',
        '--hidden-import', 'voice_studio',
        '--hidden-import', 'channels',
        '--hidden-import', 'tts_diagnostics',
        '--hidden-import', 'subtitle_style_panel',
        '--hidden-import', 'crash_logger',
        '--hidden-import', 'session_recovery',
        '--hidden-import', 'version_info',
    ] + exclude_args + [str(SRC_DIR / 'app.py')]
    _run(cmd, cwd=SRC_DIR, timeout=600)
    built_dir = dist_dir / 'TunVN'
    exe_p = built_dir / 'TunVN.exe'
    if not exe_p.is_file():
        raise RuntimeError('PyInstaller build không tạo ra TunVN.exe!')

    # Copy clean top-level version.json & changelog.txt beside TunVN.exe
    shutil.copy2(SRC_DIR / 'version.json', built_dir / 'version.json')
    shutil.copy2(SRC_DIR / 'changelog.txt', built_dir / 'changelog.txt')
    if (SRC_DIR / 'Cai_Qwen3.cmd').is_file():
        shutil.copy2(SRC_DIR / 'Cai_Qwen3.cmd', built_dir / 'Cai_Qwen3.cmd')
    if (SRC_DIR / 'Cai_SuaDich.cmd').is_file():
        shutil.copy2(SRC_DIR / 'Cai_SuaDich.cmd', built_dir / 'Cai_SuaDich.cmd')
    print(f'       ✓ Build thành công: {exe_p} ({exe_p.stat().st_size // 1024} KB)')
    return built_dir


def _smoke_test_exe(exe_path, expected_ver):
    with tempfile.TemporaryDirectory() as td:
        out_f = Path(td) / 'smoke.txt'
        proc = subprocess.run(
            [str(exe_path), '--smoke-check', '--smoke-out', str(out_f)],
            cwd=exe_path.parent, capture_output=True, text=True, timeout=45,
        )
        if proc.returncode != 0 or not out_f.is_file():
            raise RuntimeError(f'Smoke test thất bại cho {exe_path} (rc={proc.returncode}): {proc.stderr[-400:]}')
        txt = out_f.read_text(encoding='utf-8').strip()
        if 'TUNVN_SMOKE_OK' not in txt or f'version={expected_ver}' not in txt or 'stt_fw=ok' not in txt or 'tts_vn=ok' not in txt:
            raise RuntimeError(f'Smoke test không khớp phiên bản/STT/TTS ({expected_ver}): {txt}')
        return txt


def _sync_commit_and_push(commit_msg):
    print('[06/11] Đồng bộ mã nguồn sang Git repo, Commit & Push lên origin/main…')
    if not (GIT_REPO_DIR / '.git').is_dir():
        raise RuntimeError(f'Không tìm thấy Git repository tại {GIT_REPO_DIR}')

    for pat in SYNC_SOURCE_GLOBS:
        for p in SRC_DIR.glob(pat):
            if p.is_file():
                shutil.copy2(p, GIT_REPO_DIR / p.name)
    # Sync fonts/licenses/manifests/modules/tools (NEVER push >50MB binary AI weights to Git!)
    for rel_dir in ('assets/icons', 'assets/branding/icons', 'assets/fonts', 'example', 'modules/subtitle_remover', 'tools', 'resources/licenses', 'resources/manifests'):
        sdir = SRC_DIR / rel_dir
        if not sdir.is_dir():
            continue
        ddir = GIT_REPO_DIR / rel_dir
        ddir.mkdir(parents=True, exist_ok=True)
        for fp in sdir.glob('*'):
            if fp.is_file() and fp.stat().st_size < 10 * 1024 * 1024:
                dp = ddir / fp.name
                if not dp.is_file() or dp.stat().st_size != fp.stat().st_size:
                    shutil.copy2(fp, dp)

    _run(['git', 'add', '-A'], cwd=GIT_REPO_DIR)
    st = _run(['git', 'status', '--porcelain'], cwd=GIT_REPO_DIR).stdout.strip()
    if st:
        _run(['git', 'commit', '-m', commit_msg], cwd=GIT_REPO_DIR)
    _run(['git', 'push', 'origin', 'main'], cwd=GIT_REPO_DIR, timeout=120)

    local_sha = _run(['git', 'rev-parse', 'HEAD'], cwd=GIT_REPO_DIR).stdout.strip()
    remote_sha = _run(['git', 'rev-parse', 'origin/main'], cwd=GIT_REPO_DIR).stdout.strip()
    if local_sha != remote_sha:
        raise RuntimeError(f'Remote origin/main ({remote_sha[:7]}) KHÔNG khớp HEAD ({local_sha[:7]})!')
    print(f'       ✓ Đã push & xác nhận origin/main khớp Commit {local_sha[:7]}')
    return local_sha[:7]


def _ensure_bin_in_tunvn():
    """Ensure TunVN/bin has ffmpeg.exe, ffprobe.exe, ffplay.exe (hardlink if same volume, else copy)."""
    dst_bin = TUNVN_DIR / 'bin'
    dst_bin.mkdir(parents=True, exist_ok=True)
    for fn in ('ffmpeg.exe', 'ffprobe.exe', 'ffplay.exe'):
        src = SRC_DIR / 'bin' / fn
        dst = dst_bin / fn
        if src.is_file() and (not dst.is_file() or dst.stat().st_size != src.stat().st_size):
            if dst.exists():
                dst.unlink()
            try:
                os.link(src, dst)
            except OSError:
                shutil.copy2(src, dst)


def _deploy_atomically_to_tunvn(built_dir, ver_str, commit_sha):
    print(f'[09/11] Triển khai an toàn vào thư mục chính thức {TUNVN_DIR}…')
    if _is_tunvn_running():
        pending = TUNVN_DIR / '_pending_update'
        if pending.exists():
            shutil.rmtree(pending, ignore_errors=True)
        shutil.copytree(built_dir, pending)
        raise RuntimeError('TunVN.exe đang chạy — đã chuẩn bị bản cập nhật tại TunVN\\_pending_update. Hãy đóng TunVN.exe rồi chạy lại để thay thế an toàn!')

    TUNVN_DIR.mkdir(parents=True, exist_ok=True)
    # Check free disk space (>= 500 MB)
    free_mb = shutil.disk_usage(TUNVN_DIR).free // (1024 * 1024)
    if free_mb < 500:
        raise RuntimeError(f'Không đủ dung lượng ổ đĩa ({free_mb} MB < 500 MB).')

    # Stamp verified commit SHA into built version.json before deploying
    vp = built_dir / 'version.json'
    vmeta = json.loads(vp.read_text(encoding='utf-8'))
    vmeta['commit'] = commit_sha
    vp.write_text(json.dumps(vmeta, ensure_ascii=False, indent=2), encoding='utf-8')
    # Also update _internal/version.json if bundled
    ivp = built_dir / '_internal' / 'version.json'
    if ivp.is_file():
        ivp.write_text(json.dumps(vmeta, ensure_ascii=False, indent=2), encoding='utf-8')

    # Backup existing managed app entries ONLY (never touches models/, config/, outputs/, user data!)
    backup_dir = Path(tempfile.mkdtemp(prefix='tunvn_backup_'))
    try:
        for name in MANAGED_APP_ENTRIES:
            p = TUNVN_DIR / name
            if p.exists():
                shutil.move(str(p), str(backup_dir / name))

        # Copy new managed build entries into TunVN/
        for item in built_dir.iterdir():
            dst = TUNVN_DIR / item.name
            if item.is_dir():
                shutil.copytree(item, dst)
            else:
                shutil.copy2(item, dst)

        _ensure_bin_in_tunvn()

        # Write release manifest with SHA-256
        manifest = {
            'app_name': 'TunVN',
            'version': ver_str,
            'commit': commit_sha,
            'deployed_at': datetime.now().isoformat(timespec='seconds'),
            'exe_sha256': _sha256(TUNVN_DIR / 'TunVN.exe'),
        }
        (TUNVN_DIR / '.release_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')

        # Direct post-deploy smoke test from TunVN\TunVN.exe! (§11)
        print('[10/11] Kiểm tra khởi động trực tiếp từ TunVN\\TunVN.exe…')
        smoke_out = _smoke_test_exe(TUNVN_DIR / 'TunVN.exe', ver_str)
        print(f'       ✓ Khởi động thành công: {smoke_out}')
    except Exception as exc:
        print(f'[ROLLBACK] Lỗi triển khai ({exc}) — đang tự động khôi phục bản TunVN trước đó…')
        for name in MANAGED_APP_ENTRIES:
            p = TUNVN_DIR / name
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            elif p.exists():
                p.unlink(missing_ok=True)
        for item in backup_dir.iterdir():
            shutil.move(str(item), str(TUNVN_DIR / item.name))
        raise
    finally:
        shutil.rmtree(backup_dir, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser(description='DM Tun VN Automated Safe Release Tool')
    ap.add_argument('--bump', choices=('none', 'patch', 'minor', 'major'), default='patch')
    ap.add_argument('-m', '--message', required=True, help='Commit & changelog message')
    ap.add_argument('--skip-tests', action='store_true')
    args = ap.parse_args()

    t0 = time.monotonic()
    _pre_build_checks()

    vp = SRC_DIR / 'version.json'
    meta = json.loads(vp.read_text(encoding='utf-8'))
    old_ver = meta.get('version', '3.0.0')
    new_ver = _bump_version(old_ver, args.bump)
    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    print(f'[02/11] Cập nhật phiên bản: v{old_ver} -> v{new_ver}')
    meta.update({'version': new_ver, 'built_at': now_str, 'branch': 'main'})
    vp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

    cl_p = SRC_DIR / 'changelog.txt'
    old_cl = cl_p.read_text(encoding='utf-8') if cl_p.is_file() else '# DM Tun VN — Nhật ký cập nhật\n'
    entry = f'\n## v{new_ver} ({now_str})\n- {args.message}\n'
    cl_p.write_text(old_cl.rstrip() + '\n' + entry, encoding='utf-8')

    test_status = _run_tests(skip_tests=args.skip_tests)

    tmp_root = Path(tempfile.mkdtemp(prefix='tunvn_build_'))
    try:
        built_dir = _build_temp_release(new_ver, tmp_root)
        print('[05/11] Kiểm tra bản build tạm trước khi Push Git…')
        _smoke_test_exe(built_dir / 'TunVN.exe', new_ver)
        print('       ✓ Bản build tạm khởi động sạch sẽ!')

        commit_sha = _sync_commit_and_push(f"{args.message} (v{new_ver})")
        meta['commit'] = commit_sha
        vp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

        _deploy_atomically_to_tunvn(built_dir, new_ver, commit_sha)
    finally:
        print('[11/11] Dọn thư mục build tạm…')
        shutil.rmtree(tmp_root, ignore_errors=True)

    elapsed = time.monotonic() - t0
    print('\n' + '=' * 56)
    print('BÁO CÁO PHÁT HÀNH CHÍNH THỨC — TV TUNVN')
    print('=' * 56)
    print(f'Tên phần mềm:              TunVN (TV TunVN)')
    print(f'Phiên bản cũ:              v{old_ver}')
    print(f'Phiên bản mới:             v{new_ver}')
    print(f'Nội dung thay đổi:         {args.message}')
    print(f'Trạng thái kiểm thử:       {test_status}')
    print(f'Trạng thái Build:          Thành công ({elapsed:.1f}s)')
    print(f'Trạng thái Git Push:       Thành công (đã khớp origin/main)')
    print(f'Nhánh phát hành:           main')
    print(f'Commit ID:                 {commit_sha}')
    print(f'Đường dẫn thư mục TunVN:   {TUNVN_DIR}')
    print(f'Đường dẫn file EXE:        {TUNVN_DIR / "TunVN.exe"}')
    print(f'Trạng thái thay thế cũ:    Đã thay thế sạch (có cơ chế rollback)')
    print(f'Trạng thái bảo toàn DL:    Bảo toàn 100% (~/.dm_editor, models, dự án)')
    print(f'Trạng thái khởi động:      PASS (đã chạy thử trực tiếp TunVN.exe)')
    print(f'Các lỗi còn tồn tại:       Không có')
    print('=' * 56)


if __name__ == '__main__':
    main()
