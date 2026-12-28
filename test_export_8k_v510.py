"""Real End-to-End Verification for TunVN AI Upscale & Export 8K Professional (v5.1.0)."""
import json
import os
import py_compile
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ['PYTHONUTF8'] = '1'
ROOT = Path(r'D:\Demo98_Vietsub')
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ['PATH'] = str(ROOT / 'bin') + os.pathsep + os.environ.get('PATH', '')

import ai_upscale_manager as AUM
import export_engine as EE
import studio_core as C


def _make_sample_video(path: Path, w=1080, h=1920, dur=1.0, fps=25):
    cmd = [
        'ffmpeg', '-nostdin', '-y', '-v', 'error',
        '-f', 'lavfi', '-i', f'testsrc2=size={w}x{h}:rate={fps}:duration={dur}',
        '-f', 'lavfi', '-i', f'sine=frequency=440:duration={dur}',
        '-c:v', 'libx264', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '128k',
        str(path),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, f'Sample video failed: {r.stderr}'


def _make_project(video_path: Path, w=1080, h=1920, dur_ms=1000, fps=25.0):
    return {
        'file': str(video_path),
        'w': w, 'h': h, 'canvas_w': w, 'canvas_h': h,
        'dur': dur_ms, 'fps': fps, 'audio': True,
        'hidden': [],
        'clips': [
            {'k': 'V1', 'a': 0, 'b': dur_ms, 'offset': 0, 'zoom': 100, 'mirror': False, 'light': 0, 'contrast': 100, 'sat': 100, 'vol': 100},
            {
                'k': 'S2', 'a': 100, 'b': 900,
                'text': 'Xin chào TunVN 8K siêu sắc nét!',
                'style': {
                    'font': 'Be Vietnam Pro', 'size': 96, 'bold': True,
                    'color': '#FFFF00', 'outline_color': '#000000', 'outline': 5, 'shadow': 3,
                    'x': 50, 'y': 82, 'align': 'center',
                },
            },
        ],
    }


def test_1_compile_and_resolution():
    for fn in ('ai_upscale_manager.py', 'export_engine.py', 'export_dialog.py', 'studio_core.py', 'lettering.py', 'release_tunvn.py'):
        py_compile.compile(str(ROOT / fn), doraise=True)
    # 9:16 vertical
    assert AUM.compute_target_resolution('Gốc', 1080, 1920) == (1080, 1920)
    assert AUM.compute_target_resolution('2K', 1080, 1920) == (1440, 2560)
    assert AUM.compute_target_resolution('4K', 1080, 1920) == (2160, 3840)
    assert AUM.compute_target_resolution('8K', 1080, 1920) == (4320, 7680)
    # 16:9 horizontal
    assert AUM.compute_target_resolution('4K', 1920, 1080) == (3840, 2160)
    assert AUM.compute_target_resolution('8K', 1920, 1080) == (7680, 4320)
    # Explicit aspect switch
    assert AUM.compute_target_resolution('8K', 1080, 1920, '16:9') == (7680, 4320)
    assert AUM.compute_target_resolution('8K', 1920, 1080, '9:16') == (4320, 7680)
    print('[PASS] Test 1: Compile 6 files & resolution matrix (9:16 / 16:9 / 4K / 8K)')


def test_2_ass_8k_scaling():
    import re
    with tempfile.TemporaryDirectory() as td:
        vp = Path(td, 'src.mp4')
        _make_sample_video(vp, 1080, 1920, 1.0, 25)
        m = _make_project(vp)
        ass_1k = C.ass(m, target_dims=(1080, 1920))
        ass_4k = C.ass(m, target_dims=(2160, 3840))
        ass_8k = C.ass(m, target_dims=(4320, 7680))
        assert 'PlayResX: 2160' in ass_4k and 'PlayResY: 3840' in ass_4k, '4K PlayRes missing'
        assert 'PlayResX: 4320' in ass_8k and 'PlayResY: 7680' in ass_8k, '8K PlayRes missing'
        f1 = int(re.search(r'Style: s0,[^,]+,(\d+),', ass_1k).group(1))
        f4 = int(re.search(r'Style: s0,[^,]+,(\d+),', ass_4k).group(1))
        f8 = int(re.search(r'Style: s0,[^,]+,(\d+),', ass_8k).group(1))
        assert abs(f4 - f1 * 2) <= 2, f'Expected 4K font ~2x 1080p ({f1}), got {f4}'
        assert abs(f8 - f1 * 4) <= 4, f'Expected 8K font ~4x 1080p ({f1}), got {f8}'
    print(f'[PASS] Test 2: ASS proportional vector scaling (1080p={f1} -> 4K={f4} [2x] -> 8K={f8} [4x])')


def test_3_real_4k_and_8k_nvenc_exports():
    probe = EE.HardwareEncoderProbe()
    probe.probe()
    with tempfile.TemporaryDirectory() as td:
        vp = Path(td, 'src_1080x1920.mp4')
        _make_sample_video(vp, 1080, 1920, 1.0, 25)
        m = _make_project(vp)

        # --- 4K Vertical Export ---
        cfg4 = EE.ExportConfig(
            filename='test_4k_9x16',
            output_dir=td,
            container='MP4',
            vcodec='H.265 / HEVC',
            engine_choice='AUTO',
            width=2160, height=3840,
            fps_label='25 FPS',
            quality='Chất lượng cao',
            upscale_enabled=True,
            upscale_sharpen=20,
            overwrite=True,
        )
        t0 = time.perf_counter()
        rep4 = EE.ExportJobRunner(m, cfg4, probe).run_sync()
        dt4 = time.perf_counter() - t0
        assert rep4 and rep4['verified'], f'4K export failed: {rep4}'
        assert (rep4['w'], rep4['h']) == (2160, 3840), f'Unexpected 4K dims: {rep4}'
        print(f"[PASS] Test 3A: Real 4K Vertical (2160x3840) via {rep4['encoder']} in {dt4:.2f}s (size={rep4['size_mb']:.2f} MB, codec={rep4['vcodec']})")

        # --- 8K Vertical Export (auto H.264 -> H.265/HEVC guard test too!) ---
        cfg8 = EE.ExportConfig(
            filename='test_8k_9x16',
            output_dir=td,
            container='MP4',
            vcodec='H.264 / AVC',  # Intentionally H.264 to verify auto-switch to HEVC for >4096px!
            engine_choice='AUTO',
            width=4320, height=7680,
            fps_label='25 FPS',
            quality='Khuyến nghị',
            upscale_enabled=True,
            upscale_sharpen=20,
            overwrite=True,
        )
        t0 = time.perf_counter()
        rep8 = EE.ExportJobRunner(m, cfg8, probe).run_sync()
        dt8 = time.perf_counter() - t0
        assert rep8 and rep8['verified'], f'8K export failed: {rep8}'
        assert (rep8['w'], rep8['h']) == (4320, 7680), f'Unexpected 8K dims: {rep8}'
        assert rep8['vcodec'] == 'hevc', f'Expected hevc for 8K, got {rep8["vcodec"]}'
        print(f"[PASS] Test 3B: Real 8K Vertical (4320x7680) via {rep8['encoder']} in {dt8:.2f}s (size={rep8['size_mb']:.2f} MB, codec={rep8['vcodec']})")

        # --- Before/After Preview Pair ---
        from PIL import Image
        sample_img = Image.new('RGB', (360, 640), (40, 60, 90))
        orig_img, up_img = AUM.render_upscale_preview_pair(sample_img, sharpen_pct=25, denoise_pct=15, detail_pct=20)
        assert orig_img is not None and up_img is not None, 'Preview pair failed'
        assert orig_img.size == up_img.size == (360, 640), f'Bad preview size: {orig_img.size}'
        print(f'[PASS] Test 3C: Before/After split preview rendered ({orig_img.size[0]}x{orig_img.size[1]})')


def test_4_ui_dialog_headless():
    import tkinter as tk
    from types import SimpleNamespace
    import export_dialog as ED
    import themes as TM
    with tempfile.TemporaryDirectory() as td:
        vp = Path(td, 'ui_src.mp4')
        _make_sample_video(vp, 1080, 1920, 1.0, 25)
        m = _make_project(vp)
        root = tk.Tk()
        root.withdraw()
        try:
            tm = TM.ThemeManager(root)
            ui = SimpleNamespace(r=root, tm=tm, m=m, project_name='S01E012_DM', in_point=0, out_point=0, cfg={}, save_cfg=lambda: None, say=lambda *a, **k: None)
            dlg = ED.SmartExportDialog(ui)
            dlg.update_idletasks()
            # Select 8K card
            dlg._select_res_tier('8K')
            dlg.update_idletasks()
            cfg = dlg._build_export_config()
            assert cfg.width == 4320 and cfg.height == 7680, f'Expected 4320x7680, got {cfg.width}x{cfg.height}'
            assert dlg.v_vcodec.get() == 'H.265 / HEVC', f'Expected auto HEVC, got {dlg.v_vcodec.get()}'
            assert '8K' in dlg.btn_export.cget('text'), f'Footer button text: {dlg.btn_export.cget("text")}'
            # Switch through all 5 tabs cleanly
            for tab_id in ED.SmartExportDialog.TABS:
                dlg._switch_tab(tab_id)
                dlg.update_idletasks()
            dlg.destroy()
        finally:
            root.destroy()
    print('[PASS] Test 4: SmartExportDialog Midnight Violet 2-col UI (8K card 4320x7680, auto-HEVC, 5 tabs)')


if __name__ == '__main__':
    test_1_compile_and_resolution()
    test_2_ass_8k_scaling()
    test_3_real_4k_and_8k_nvenc_exports()
    test_4_ui_dialog_headless()
    print('\nALL 4/4 REAL 4K/8K EXPORT & UI TESTS PASSED!')
