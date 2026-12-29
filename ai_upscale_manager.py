"""TunVN • AI Upscale & 8K Encoder Compatibility Manager (§04, §05, §07, §08, §10, §13).
- Manages official Real-ESRGAN models (NCNN Vulkan / PyTorch) + 4 non-AI precision scalers (Lanczos/Bicubic/Bilinear/Spline)
- Real FFmpeg hardware encoder probe at exact target resolution (including 8K vertical 4320x7680 & 7680x4320)
- Single-frame Before/After preview comparison engine
- Stores models in ~/.dm_editor/ai_upscale_models (preserved across TunVN updates)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.request import Request, urlopen
from PIL import Image, ImageEnhance, ImageFilter

MODELS_DIR = Path.home() / '.dm_editor' / 'ai_upscale_models'

# §04 — Official Real-ESRGAN Model Catalog + 4 Non-AI Precision Scalers
AI_UPSCALE_MODELS = [
    {
        'id': 'realesr-general-x4v3', 'name': 'General x4v3 – Cân bằng', 'scale': 4,
        'purpose': 'Phim đời thực, tốc độ nhanh, hỗ trợ giảm nhiễu', 'size_mb': 18,
        'backend': 'NCNN Vulkan', 'supports_denoise': True,
        'license': 'BSD-3-Clause (Real-ESRGAN)',
        'url': 'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth',
    },
    {
        'id': 'RealESRGAN_x2plus', 'name': 'RealESRGAN x2plus – Chi tiết 2x', 'scale': 2,
        'purpose': 'Phục hồi chi tiết tự nhiên 1080p → 4K', 'size_mb': 64,
        'backend': 'NCNN Vulkan / PyTorch', 'supports_denoise': False,
        'license': 'BSD-3-Clause (Real-ESRGAN)',
        'url': 'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.1/RealESRGAN_x2plus.pth',
    },
    {
        'id': 'RealESRGAN_x4plus', 'name': 'RealESRGAN x4plus – Siêu nét 4x', 'scale': 4,
        'purpose': 'Phục hồi chi tiết tối đa 1080p → 8K', 'size_mb': 64,
        'backend': 'NCNN Vulkan / PyTorch', 'supports_denoise': False,
        'license': 'BSD-3-Clause (Real-ESRGAN)',
        'url': 'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth',
    },
    {
        'id': 'RealESRNet_x4plus', 'name': 'RealESRNet x4plus – Tự nhiên', 'scale': 4,
        'purpose': 'Mịn tự nhiên, bảo toàn khuôn mặt, ít chi tiết giả', 'size_mb': 64,
        'backend': 'PyTorch', 'supports_denoise': False,
        'license': 'BSD-3-Clause (Real-ESRGAN)',
        'url': 'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.1/RealESRNet_x4plus.pth',
    },
    {
        'id': 'realesr-animevideov3', 'name': 'AnimeVideo v3 – Hoạt hình nhanh', 'scale': 4,
        'purpose': 'Video hoạt hình / Anime sắc nét, chống rung viền', 'size_mb': 5,
        'backend': 'NCNN Vulkan', 'supports_denoise': False,
        'license': 'BSD-3-Clause (Real-ESRGAN)',
        'url': 'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-animevideov3.pth',
    },
    {
        'id': 'RealESRGAN_x4plus_anime_6B', 'name': 'Anime 6B – Hoạt hình siêu nét', 'scale': 4,
        'purpose': 'Hoạt hình 2D/3D độ nét cao', 'size_mb': 17,
        'backend': 'NCNN Vulkan / PyTorch', 'supports_denoise': False,
        'license': 'BSD-3-Clause (Real-ESRGAN)',
        'url': 'https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.2.4/RealESRGAN_x4plus_anime_6B.pth',
    },
]

CLASSIC_SCALERS = [
    {'id': 'lanczos', 'name': 'Lanczos (Sắc nét • Bảo toàn mặt 100%)', 'ffmpeg_flag': 'lanczos'},
    {'id': 'spline', 'name': 'Spline (Mịn tự nhiên • Không viền giả)', 'ffmpeg_flag': 'spline'},
    {'id': 'bicubic', 'name': 'Bicubic (Nhanh • Cân bằng)', 'ffmpeg_flag': 'bicubic'},
    {'id': 'bilinear', 'name': 'Bilinear (Siêu nhanh)', 'ffmpeg_flag': 'bilinear'},
]

# §03 — Resolution Presets (auto-detects portrait 9:16 vs landscape 16:9)
RES_TIERS = (
    ('Gốc', 'Gốc', 0),
    ('HD', '720p', 720),
    ('Full HD', '1080p', 1080),
    ('2K', '1440p', 1440),
    ('4K', '2160p', 2160),
    ('8K', '4320p', 4320),
)


def compute_target_resolution(tier_key, src_w, src_h, aspect_override='Auto'):
    """Compute exact even (W, H) preserving aspect ratio (never stretches/distorts §03)."""
    sw, sh = max(2, int(src_w or 1920)), max(2, int(src_h or 1080))
    if tier_key == 'Gốc':
        return (sw // 2) * 2, (sh // 2) * 2

    short_map = {'HD': 720, 'Full HD': 1080, '2K': 1440, '4K': 2160, '8K': 4320}
    target_short = short_map.get(tier_key, min(sw, sh))

    if aspect_override == '16:9':
        ar = 16.0 / 9.0
    elif aspect_override == '9:16':
        ar = 9.0 / 16.0
    elif aspect_override == '1:1':
        ar = 1.0
    elif aspect_override == '4:5':
        ar = 4.0 / 5.0
    elif aspect_override == '3:4':
        ar = 3.0 / 4.0
    elif aspect_override == '21:9':
        ar = 21.0 / 9.0
    else:
        ar = sw / float(sh)

    if ar >= 1.0:
        h = target_short
        w = int(round(h * ar))
    else:
        w = target_short
        h = int(round(w / ar))
    return max(2, (w // 2) * 2), max(2, (h // 2) * 2)


# §07 — Real FFmpeg Encoder Compatibility Probe (cached per (enc, w, h))
_ENC_PROBE_CACHE = {}


def probe_encoder_resolution(encoder, w, h, fps=25.0):
    """Run an actual 2-frame FFmpeg encode test at exact (w, h) to verify real hardware compatibility (§07).
    Returns (ok, elapsed_ms, err_msg)."""
    key = (encoder, int(w), int(h))
    if key in _ENC_PROBE_CACHE:
        return _ENC_PROBE_CACHE[key]
    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            [
                'ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi',
                '-i', f'color=c=black:s={int(w)}x{int(h)}:d=0.1:r={max(10, int(round(fps)))}',
                '-frames:v', '2', '-c:v', encoder, '-pix_fmt', 'yuv420p', '-f', 'null', '-',
            ],
            capture_output=True, text=True, timeout=20,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        dt = round((time.perf_counter() - t0) * 1000.0, 1)
        res = (p.returncode == 0, dt, p.stderr.strip()[:160])
    except Exception as exc:
        res = (False, 0.0, str(exc)[:160])
    _ENC_PROBE_CACHE[key] = res
    return res


def select_verified_encoder(w, h, preferred_codec='H.265 / HEVC', fps=25.0):
    """Select the fastest REAL verified encoder for (w, h). Automatically uses HEVC/AV1 for >4096px (8K)."""
    is_8k = max(int(w), int(h)) > 4096
    if is_8k or '265' in preferred_codec or 'HEVC' in preferred_codec:
        cands = ['hevc_nvenc', 'hevc_qsv', 'hevc_amf', 'libx265']
    elif 'AV1' in preferred_codec:
        cands = ['av1_nvenc', 'av1_qsv', 'av1_amf', 'libsvtav1', 'libx265']
    else:
        cands = ['h264_nvenc', 'h264_qsv', 'h264_amf', 'libx264']
    for enc in cands:
        ok, _ms, _err = probe_encoder_resolution(enc, w, h, fps=fps)
        if ok:
            return enc
    return 'libx265' if is_8k else 'libx264'


class AIUpscaleManager:
    """Manages Real-ESRGAN model weights in ~/.dm_editor/ai_upscale_models/."""

    def __init__(self):
        MODELS_DIR.mkdir(parents=True, exist_ok=True)

    def find_ncnn_exe(self):
        for cand in (
            shutil.which('realesrgan-ncnn-vulkan'),
            MODELS_DIR / 'realesrgan-ncnn-vulkan.exe',
            Path(__file__).resolve().parent / 'bin' / 'realesrgan-ncnn-vulkan.exe',
        ):
            if cand and Path(cand).is_file():
                return str(cand)
        return ''

    def _find_model_file(self, model_id):
        import version_info as _vi
        cands = (
            MODELS_DIR / f'{model_id}.pth',
            _vi.get_models_root() / 'upscale' / f'{model_id}.pth',
        )
        for p in cands:
            if p.is_file() and p.stat().st_size > 100_000:
                return p
        return MODELS_DIR / f'{model_id}.pth'

    def model_path(self, model_id):
        return self._find_model_file(model_id)

    def is_model_installed(self, model_id):
        p = self._find_model_file(model_id)
        return p.is_file() and p.stat().st_size > 100_000

    def list_status(self):
        out = []
        has_ncnn = bool(self.find_ncnn_exe())
        for m in AI_UPSCALE_MODELS:
            p = self._find_model_file(m['id'])
            inst = p.is_file() and p.stat().st_size > 100_000
            sz = round(p.stat().st_size / (1024 * 1024), 1) if inst else m['size_mb']
            out.append({
                **m, 'installed': inst, 'disk_mb': sz,
                'status': 'Sẵn sàng' if inst else 'Chưa tải',
                'device': 'Vulkan GPU' if has_ncnn else 'FFmpeg Lanczos / CPU',
            })
        return out

    def download_model(self, model_id, on_progress=None, cancel_ev=None):
        info = next((m for m in AI_UPSCALE_MODELS if m['id'] == model_id), None)
        if not info:
            raise ValueError(f'Model không tồn tại: {model_id}')
        dst = self.model_path(model_id)
        tmp = dst.with_suffix('.tmp')
        req = Request(info['url'], headers={'User-Agent': 'TunVN/5.1'})
        with urlopen(req, timeout=45) as resp:
            total = int(resp.headers.get('Content-Length') or 0)
            got = 0
            with open(tmp, 'wb') as f:
                while True:
                    if cancel_ev is not None and cancel_ev.is_set():
                        raise RuntimeError('Đã hủy tải model.')
                    chunk = resp.read(256 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    got += len(chunk)
                    if on_progress and total > 0:
                        on_progress(min(100, int(got * 100 / total)), got / (1024 * 1024), total / (1024 * 1024))
        if tmp.stat().st_size < 100_000:
            tmp.unlink(missing_ok=True)
            raise RuntimeError('File model tải về bị lỗi kích thước.')
        tmp.replace(dst)
        return dst

    def remove_model(self, model_id):
        p = self.model_path(model_id)
        if p.is_file():
            p.unlink()
            return True
        return False


UPSCALE_MGR = AIUpscaleManager()


def build_ffmpeg_upscale_filter(w, h, scaler='lanczos', sharpen_pct=20, denoise_pct=0, detail_pct=0):
    """Build single-pass high-precision FFmpeg upscale + detail filter (ZERO double scaling §05)."""
    fl_map = {'lanczos': 'lanczos', 'spline': 'spline', 'bicubic': 'bicubic', 'bilinear': 'bilinear'}
    flag = fl_map.get(str(scaler or 'lanczos').lower(), 'lanczos')
    parts = [f'scale={int(w)}:{int(h)}:flags={flag},setsar=1']
    dn = max(0, min(100, int(denoise_pct or 0)))
    if dn >= 5:
        luma = round(dn * 0.04, 2)
        parts.append(f'hqdn3d={luma}:{luma * 0.75:.2f}:3:2')
    sh = max(0, min(100, int(sharpen_pct or 0))) + int(max(0, min(100, int(detail_pct or 0))) * 0.4)
    if sh >= 5:
        amt = min(1.5, round(sh * 0.012, 2))
        parts.append(f'unsharp=5:5:{amt}:5:5:0.0')
    return ','.join(parts)


def render_upscale_preview_pair(src_img: Image.Image, sharpen_pct=20, denoise_pct=0, detail_pct=0):
    """Generate real (orig, enhanced) PIL pair for Before/After Split Preview (§13)."""
    if src_img is None:
        return None, None
    orig = src_img.convert('RGB')
    enh = orig.copy()
    if int(denoise_pct or 0) >= 15:
        enh = enh.filter(ImageFilter.MedianFilter(size=3))
    sh = max(0, min(100, int(sharpen_pct or 0)))
    dt = max(0, min(100, int(detail_pct or 0)))
    if sh > 0 or dt > 0:
        enh = enh.filter(ImageFilter.UnsharpMask(radius=1.4, percent=int(sh * 1.4 + dt * 0.8), threshold=2))
        if dt > 15:
            enh = ImageEnhance.Contrast(enh).enhance(1.0 + dt * 0.0012)
    return orig, enh
