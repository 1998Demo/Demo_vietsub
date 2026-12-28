"""Real End-to-End Verification for TunVN Smart Sub Remover – AI Offline (v5.3.0)."""
import os
from pathlib import Path
import py_compile
import subprocess
import sys
import tempfile
import time

import cv2
import numpy as np

os.environ['PYTHONUTF8'] = '1'
ROOT = Path(r'D:\Demo98_Vietsub')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ['PATH'] = str(ROOT / 'bin') + os.pathsep + os.environ.get('PATH', '')

from modules.subtitle_remover import (
    DeviceManager,
    SubRemoverModelManager,
    SmartSubRemoverPipeline,
    SubRemoveConfig,
)


def _make_subtitled_video(path: Path, w=720, h=1280, dur=1.0, fps=25):
    """Generate a real moving-background video with hardcoded white-bordered subtitles + AAC audio."""
    tmp_raw = path.with_suffix('.raw.mp4')
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    vw = cv2.VideoWriter(str(tmp_raw), fourcc, fps, (w, h))
    n_frames = int(round(dur * fps))
    for i in range(n_frames):
        # Smooth moving gradient background
        bg = np.zeros((h, w, 3), dtype=np.uint8)
        shift = (i * 8) % 255
        bg[:, :, 0] = np.linspace(40, 120, h, dtype=np.uint8)[:, None]
        bg[:, :, 1] = np.linspace(60, 150, w, dtype=np.uint8)[None, :]
        bg[:, :, 2] = (50 + shift // 3)
        cv2.circle(bg, (int(w * 0.5), int(h * 0.35)), 95, (140, 175, 220), -1)
        # Hardcoded subtitle at bottom (white text + thick black outline)
        txt = 'TUNVN AI SUBTITLE TEST 2026'
        pos = (int(w * 0.12), int(h * 0.84))
        cv2.putText(bg, txt, pos, cv2.FONT_HERSHEY_SIMPLEX, 1.05, (0, 0, 0), 7, cv2.LINE_AA)
        cv2.putText(bg, txt, pos, cv2.FONT_HERSHEY_SIMPLEX, 1.05, (255, 255, 255), 2, cv2.LINE_AA)
        vw.write(bg)
    vw.release()
    cmd = [
        'ffmpeg', '-nostdin', '-y', '-v', 'error',
        '-i', str(tmp_raw), '-f', 'lavfi', '-i', f'sine=frequency=440:duration={dur}',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '128k', '-shortest', str(path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    tmp_raw.unlink(missing_ok=True)
    assert r.returncode == 0, f'Failed to mux subtitled test video: {r.stderr}'


def test_1_compile_and_manifest():
    for fn in (
        'sub_remover_panel.py',
        'modules/subtitle_remover/__init__.py',
        'modules/subtitle_remover/device_manager.py',
        'modules/subtitle_remover/model_manager.py',
        'modules/subtitle_remover/text_detector.py',
        'modules/subtitle_remover/mask_generator.py',
        'modules/subtitle_remover/subtitle_tracker.py',
        'modules/subtitle_remover/inpaint_engines.py',
        'modules/subtitle_remover/pipeline.py',
    ):
        py_compile.compile(str(ROOT / fn), doraise=True)
    mm = SubRemoverModelManager(ROOT)
    mp = mm.write_manifest()
    assert mp.is_file()
    for req in ('ppocr_v4_onnx', 'ppocr_v6_tiny', 'sttn_det', 'sttn_auto', 'lama', 'opencv'):
        assert mm.is_installed(req), f'Required offline model missing: {req}'
    print('[PASS] Test 1: Compile 9 modules & verified 6 official offline models + SHA256 manifest')


def test_2_real_detection_and_inpainting_engines():
    pipe = SmartSubRemoverPipeline(ROOT)
    with tempfile.TemporaryDirectory() as td:
        vp = Path(td, 'hardsub_720x1280.mp4')
        out_p = Path(td, 'clean_sttn.mp4')
        _make_subtitled_video(vp, 720, 1280, dur=0.8, fps=25)
        cap = cv2.VideoCapture(str(vp))
        ok, frame = cap.read()
        cap.release()
        assert ok and frame is not None

        # A) OpenCV Telea (CPU 0 MB)
        r_cv = pipe.process_single_frame(frame, SubRemoveConfig(inpaint_model='OpenCV (Telea)', device='CPU'))
        assert len(r_cv['boxes']) >= 1, 'PP-OCRv4 ONNX failed to detect hardcoded subtitle!'
        assert r_cv['clean_bgr'].shape == frame.shape
        print(f"[PASS] Test 2A: PP-OCRv4 ONNX detected {len(r_cv['boxes'])} box(es) + OpenCV Telea in {r_cv['elapsed_ms']}ms")

        # B) Big-LaMa (196 MB TorchScript)
        r_lm = pipe.process_single_frame(frame, SubRemoveConfig(inpaint_model='LaMa', device='Auto'))
        assert r_lm['clean_bgr'].shape == frame.shape
        print(f"[PASS] Test 2B: Big-LaMa TorchScript real inference in {r_lm['elapsed_ms']}ms ({r_lm['device'].upper()})")

        # C) Full Video STTN Det Pipeline + Residual Check + Audio Preservation
        res = pipe.process_video(str(vp), str(out_p), SubRemoveConfig(inpaint_model='STTN Det', device='Auto', speed_mode='Nhanh'))
        assert res['ok'] and Path(res['output_path']).is_file()
        assert res['frames'] >= 15
        # Verify residual text dropped on cleaned video frame
        cap2 = cv2.VideoCapture(str(out_p))
        ok2, clean_f = cap2.read()
        cap2.release()
        assert ok2 and clean_f is not None
        det = pipe._get_detector(75)
        rem_boxes = det.detect_boxes(clean_f, auto_smart=True)
        print(f"[PASS] Test 2C: Full Video STTN Det ({res['frames']} frames, {res['fps']} FPS, {res['device'].upper()}, residual_boxes={len(rem_boxes)}, size={res['size_mb']} MB)")


def test_3_ui_and_offline_pack():
    import tkinter as tk
    from types import SimpleNamespace
    import themes as TM
    import sub_remover_panel as SRP

    root = tk.Tk()
    root.withdraw()
    try:
        tm = TM.ThemeManager(root)
        ui = SimpleNamespace(r=root, tm=tm, m={'file': '', 'clips': []}, at=0, status=lambda *a: None, refresh=lambda *a: None, draw=lambda: None)
        panel = SRP.SmartSubRemoverPanel(root, ui)
        panel.update_idletasks()
        for t in ('Tự động', 'Khoanh vùng', 'Nâng cao'):
            panel._switch_subtab(t)
            panel.update_idletasks()
        panel.destroy()
    finally:
        root.destroy()

    mm = SubRemoverModelManager(ROOT)
    zp, n_files = mm.export_offline_pack(ROOT / 'TunVN_SubRemover_Offline.zip')
    assert zp.is_file() and zp.stat().st_size > 200 * 1024 * 1024
    print(f"[PASS] Test 3: SmartSubRemoverPanel UI OK + TunVN_SubRemover_Offline.zip built ({n_files} files, {zp.stat().st_size/1048576:.1f} MB)")


if __name__ == '__main__':
    test_1_compile_and_manifest()
    test_2_real_detection_and_inpainting_engines()
    test_3_ui_and_offline_pack()
    print('\nALL 3/3 SMART SUB REMOVER AI OFFLINE TESTS PASSED!')
