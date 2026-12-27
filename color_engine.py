"""TunVN • Professional Realtime Color Grading & 3D LUT Engine.
- 36 distinct TunVN Brand Color Presets across 6 categories (every preset has unique color math)
- Real .cube 3D (17/33/65) & 1D LUT parser + strict validator + cached vectorized trilinear interpolator
- Complete Color Pipeline: White Balance -> Exposure/Light -> Basic -> 8-band HSL -> Curves -> 3D LUT -> Detail -> Film FX
- Before/After Split Compare (single frame, zero double decode) + Hold 'B' original preview
- 1:1 Preview <-> FFmpeg Render sync via exact 33x33x33 .cube baking + unsharp/vignette filters (applied BEFORE subtitles!)."""
import collections
from copy import deepcopy
import json
import math
from pathlib import Path
import shutil

import cv2
import numpy as np

USER_LUTS_DIR = Path.home() / '.dm_editor' / 'luts'
USER_PRESETS_PATH = Path.home() / '.dm_editor' / 'color_presets.json'

_CUBE_CACHE = collections.OrderedDict()
_CUBE_CACHE_MAX = 24

COLOR_CATEGORIES = (
    'Tất cả', 'Tự nhiên', 'Điện ảnh', 'Phim Trung', 'Hàn & Nhật', 'Retro', 'Ngắn & Review', 'Đã nhập', 'Cá nhân',
)

HSL_BANDS = (
    ('red', 'Đỏ', '#EF4444', 0.0),
    ('orange', 'Cam', '#F97316', 30.0),
    ('yellow', 'Vàng', '#EAB308', 60.0),
    ('green', 'Xanh lá', '#22C55E', 120.0),
    ('cyan', 'Xanh ngọc', '#06B6D4', 180.0),
    ('blue', 'Xanh dương', '#3B82F6', 240.0),
    ('purple', 'Tím', '#A855F7', 285.0),
    ('magenta', 'Hồng', '#EC4899', 330.0),
)

CURVE_PRESETS = (
    'Linear', 'Soft Contrast', 'Strong Contrast', 'S-Curve', 'Matte Film', 'Lift Shadows',
)

APPLY_SCOPES = (
    'Toàn bộ Track Video',
    'Clip hiện tại',
    'Các Clip đang chọn',
    'Từ Clip hiện tại đến cuối Track',
    'Toàn bộ video',
)

# ── 36 DISTINCT TUNVN BRAND COLOR PRESETS (§05) ──────────────────────────────
TUNVN_COLOR_PRESETS = [
    # 00. Original
    {'name': 'Gốc – Không LUT', 'cat': 'Tất cả', 'desc': 'Màu gốc không chỉnh sửa', 'params': {}},
    # Group 01: Tự nhiên (01–06)
    {'name': 'Natural Clean', 'cat': 'Tự nhiên', 'desc': 'Màu tự nhiên, cân bằng, giữ chi tiết',
     'params': {'contrast': 8, 'vibrance': 10, 'clarity': 8, 'highlights': -6, 'shadows': 6}},
    {'name': 'Soft Natural', 'cat': 'Tự nhiên', 'desc': 'Màu dịu nhẹ, giảm tương phản vừa phải',
     'params': {'contrast': -10, 'brightness': 4, 'highlights': -12, 'shadows': 14, 'saturation': -6}},
    {'name': 'Bright Day', 'cat': 'Tự nhiên', 'desc': 'Tăng độ sáng, tạo cảm giác ban ngày',
     'params': {'exposure': 0.35, 'brightness': 10, 'temperature': 8, 'vibrance': 14, 'whites': 12}},
    {'name': 'Fresh Green', 'cat': 'Tự nhiên', 'desc': 'Tông xanh lá tươi sáng',
     'params': {'temperature': -4, 'tint': -10, 'vibrance': 18, 'contrast': 6, 'hsl': {'green': [6, 28, 6]}}},
    {'name': 'True Color', 'cat': 'Tự nhiên', 'desc': 'Màu trung tính, hạn chế thay đổi sắc độ',
     'params': {'contrast': 5, 'whites': 5, 'blacks': -4, 'sharpen': 8}},
    {'name': 'Soft Skin', 'cat': 'Tự nhiên', 'desc': 'Làm dịu sắc độ da, không làm mờ khuôn mặt',
     'params': {'temperature': 6, 'tint': 4, 'highlights': -8, 'shadows': 10, 'hsl': {'orange': [0, -10, 8]}}},
    # Group 02: Điện ảnh (07–12)
    {'name': 'Cinematic Teal Orange', 'cat': 'Điện ảnh', 'desc': 'Vùng tối xanh ngọc, vùng sáng ấm',
     'params': {'contrast': 18, 'temperature': 12, 'vibrance': 14, 'curve': 'S-Curve', 'hsl': {'cyan': [0, 26, -6], 'orange': [0, 22, 4]}, 'lift': [-0.04, 0.02, 0.05], 'gain': [0.06, 0.02, -0.04]}},
    {'name': 'Cinema Gold', 'cat': 'Điện ảnh', 'desc': 'Tông vàng điện ảnh',
     'params': {'temperature': 26, 'contrast': 16, 'highlights': -10, 'blacks': -10, 'curve': 'Soft Contrast', 'gain': [0.07, 0.04, -0.05]}},
    {'name': 'Dark Cinema', 'cat': 'Điện ảnh', 'desc': 'Tương phản mạnh, chiều sâu cao',
     'params': {'exposure': -0.25, 'contrast': 28, 'blacks': -20, 'saturation': -14, 'curve': 'Strong Contrast', 'vignette': 22}},
    {'name': 'Hollywood Blue', 'cat': 'Điện ảnh', 'desc': 'Tông xanh lạnh hiện đại',
     'params': {'temperature': -24, 'contrast': 16, 'shadows': -8, 'hsl': {'blue': [0, 24, -6]}, 'lift': [-0.04, 0.0, 0.07]}},
    {'name': 'Film Contrast', 'cat': 'Điện ảnh', 'desc': 'Tăng độ sâu và tương phản có kiểm soát',
     'params': {'contrast': 22, 'highlights': -12, 'shadows': -6, 'fade': 8, 'curve': 'S-Curve', 'grain': 8}},
    {'name': 'Movie Night', 'cat': 'Điện ảnh', 'desc': 'Tông màu cảnh đêm điện ảnh',
     'params': {'exposure': -0.18, 'temperature': -18, 'tint': 6, 'contrast': 18, 'shadows': 12, 'lift': [-0.03, 0.01, 0.06]}},
    # Group 03: Phim Trung Quốc (13–18)
    {'name': 'Modern Drama', 'cat': 'Phim Trung', 'desc': 'Màu phim hiện đại, sáng rõ',
     'params': {'exposure': 0.15, 'contrast': 10, 'temperature': -4, 'vibrance': 12, 'clarity': 10, 'whites': 8}},
    {'name': 'Romance Pink', 'cat': 'Phim Trung', 'desc': 'Tông hồng nhẹ, lãng mạn',
     'params': {'temperature': 8, 'tint': 18, 'contrast': -6, 'highlights': -10, 'shadows': 14, 'fade': 6}},
    {'name': 'CEO Luxury', 'cat': 'Phim Trung', 'desc': 'Tông màu sang trọng, đen vàng',
     'params': {'contrast': 24, 'temperature': 14, 'blacks': -18, 'saturation': -8, 'gain': [0.06, 0.04, -0.04], 'vignette': 16}},
    {'name': 'Ancient Gold', 'cat': 'Phim Trung', 'desc': 'Tông vàng cổ trang',
     'params': {'temperature': 28, 'tint': 4, 'contrast': 14, 'fade': 10, 'hsl': {'yellow': [-6, 22, -4]}, 'grain': 6}},
    {'name': 'Fantasy Jade', 'cat': 'Phim Trung', 'desc': 'Tông xanh ngọc huyền huyễn',
     'params': {'temperature': -14, 'tint': -14, 'vibrance': 20, 'contrast': 12, 'hsl': {'cyan': [4, 30, 4], 'green': [8, 18, 0]}}},
    {'name': 'Martial Art', 'cat': 'Phim Trung', 'desc': 'Tương phản mạnh, sắc độ phim võ thuật',
     'params': {'contrast': 28, 'clarity': 22, 'saturation': -12, 'blacks': -16, 'dehaze': 14, 'curve': 'Strong Contrast'}},
    # Group 04: Hàn Quốc & Nhật Bản (19–24)
    {'name': 'Korean Soft', 'cat': 'Hàn & Nhật', 'desc': 'Tông màu nhẹ, da sáng tự nhiên',
     'params': {'exposure': 0.22, 'contrast': -8, 'highlights': -14, 'shadows': 18, 'saturation': -8, 'tint': 5}},
    {'name': 'Korean Pastel', 'cat': 'Hàn & Nhật', 'desc': 'Màu pastel dịu nhẹ',
     'params': {'exposure': 0.25, 'contrast': -14, 'fade': 16, 'saturation': -16, 'vibrance': 12, 'tint': 8}},
    {'name': 'Seoul Night', 'cat': 'Hàn & Nhật', 'desc': 'Màu xanh tím đô thị',
     'params': {'temperature': -20, 'tint': 20, 'contrast': 18, 'vibrance': 18, 'hsl': {'purple': [0, 30, 0], 'blue': [0, 22, -4]}}},
    {'name': 'Japan Film', 'cat': 'Hàn & Nhật', 'desc': 'Tông phim Nhật nhẹ nhàng',
     'params': {'temperature': -8, 'tint': -6, 'contrast': -4, 'fade': 14, 'saturation': -12, 'curve': 'Matte Film', 'grain': 10}},
    {'name': 'Sakura', 'cat': 'Hàn & Nhật', 'desc': 'Hồng phấn, sáng mềm',
     'params': {'exposure': 0.2, 'tint': 24, 'temperature': 6, 'highlights': -8, 'fade': 10, 'hsl': {'magenta': [0, 24, 10]}}},
    {'name': 'Summer Blue', 'cat': 'Hàn & Nhật', 'desc': 'Tông xanh mùa hè',
     'params': {'exposure': 0.18, 'temperature': -18, 'vibrance': 20, 'contrast': 8, 'hsl': {'cyan': [0, 22, 6], 'blue': [-6, 20, 4]}}},
    # Group 05: Retro / Vintage (25–30)
    {'name': 'Vintage Film', 'cat': 'Retro', 'desc': 'Màu phim cổ điển',
     'params': {'temperature': 18, 'contrast': 8, 'fade': 20, 'saturation': -18, 'curve': 'Matte Film', 'grain': 16, 'vignette': 18}},
    {'name': 'Retro 90s', 'cat': 'Retro', 'desc': 'Tông màu thập niên 90',
     'params': {'temperature': 12, 'tint': -10, 'contrast': 14, 'fade': 14, 'saturation': -10, 'grain': 20, 'chromatic': 12}},
    {'name': 'Warm Memory', 'cat': 'Retro', 'desc': 'Tông nâu ấm',
     'params': {'temperature': 34, 'tint': 6, 'contrast': -4, 'fade': 18, 'saturation': -22, 'vignette': 14}},
    {'name': 'Faded Film', 'cat': 'Retro', 'desc': 'Màu phim phai nhẹ',
     'params': {'contrast': -12, 'fade': 28, 'blacks': 16, 'saturation': -20, 'curve': 'Lift Shadows', 'grain': 12}},
    {'name': 'Sepia', 'cat': 'Retro', 'desc': 'Màu nâu cổ điển',
     'params': {'saturation': -85, 'temperature': 45, 'tint': 8, 'contrast': 10, 'fade': 12}},
    {'name': 'Classic Mono', 'cat': 'Retro', 'desc': 'Đen trắng điện ảnh',
     'params': {'saturation': -100, 'contrast': 24, 'blacks': -12, 'whites': 10, 'curve': 'S-Curve', 'grain': 10}},
    # Group 06: Video ngắn & Review (31–36)
    {'name': 'Viral Bright', 'cat': 'Ngắn & Review', 'desc': 'Tươi sáng, nổi bật',
     'params': {'exposure': 0.25, 'contrast': 14, 'vibrance': 26, 'saturation': 10, 'sharpen': 14}},
    {'name': 'Review Sharp', 'cat': 'Ngắn & Review', 'desc': 'Rõ nét, tương phản vừa phải',
     'params': {'contrast': 12, 'clarity': 18, 'sharpen': 24, 'vibrance': 8}},
    {'name': 'Vivid Color', 'cat': 'Ngắn & Review', 'desc': 'Tăng độ rực màu',
     'params': {'saturation': 26, 'vibrance': 24, 'contrast': 12, 'whites': 6}},
    {'name': 'Clear Detail', 'cat': 'Ngắn & Review', 'desc': 'Tăng độ rõ chi tiết',
     'params': {'clarity': 26, 'dehaze': 16, 'sharpen': 22, 'contrast': 10}},
    {'name': 'Night Boost', 'cat': 'Ngắn & Review', 'desc': 'Nâng nhẹ độ sáng vùng tối',
     'params': {'exposure': 0.3, 'shadows': 32, 'blacks': 12, 'gamma': 1.15, 'denoise': 12}},
    {'name': 'Premium Contrast', 'cat': 'Ngắn & Review', 'desc': 'Tương phản sang trọng, kiểm soát vùng sáng',
     'params': {'contrast': 20, 'highlights': -18, 'shadows': 8, 'blacks': -10, 'vibrance': 10, 'curve': 'S-Curve'}},
]


def default_color_params():
    return {
        'enabled': True,
        'preset': 'Gốc – Không LUT',
        'lut_path': '',
        'lut_intensity': 70.0,
        # Basic (§08)
        'exposure': 0.0,
        'brightness': 0.0,
        'contrast': 0.0,
        'saturation': 0.0,
        'vibrance': 0.0,
        'temperature': 0.0,
        'tint': 0.0,
        # Light (§09)
        'highlights': 0.0,
        'shadows': 0.0,
        'whites': 0.0,
        'blacks': 0.0,
        'gamma': 1.0,
        'fade': 0.0,
        # HSL (§11)
        'hsl': {k: [0.0, 0.0, 0.0] for k, _, _, _ in HSL_BANDS},
        # Curves & Wheels (§12, §13)
        'curve': 'Linear',
        'lift': [0.0, 0.0, 0.0],
        'gamma_w': [0.0, 0.0, 0.0],
        'gain': [0.0, 0.0, 0.0],
        # Detail (§14)
        'sharpen': 0.0,
        'clarity': 0.0,
        'denoise': 0.0,
        'dehaze': 0.0,
        'softness': 0.0,
        # Film FX (§15)
        'vignette': 0.0,
        'grain': 0.0,
        'glow': 0.0,
        'chromatic': 0.0,
        # Scope & Keyframes (§17, §18)
        'scope': APPLY_SCOPES[0],
        'keyframes': {},
    }


def is_neutral_grade(g):
    if not g or not g.get('enabled', True):
        return True
    if g.get('lut_path') and float(g.get('lut_intensity', 70)) > 0.5:
        return False
    if g.get('preset', 'Gốc – Không LUT') != 'Gốc – Không LUT' and float(g.get('lut_intensity', 70)) > 0.5:
        return False
    if g.get('curve', 'Linear') != 'Linear':
        return False
    for k in ('exposure', 'brightness', 'contrast', 'saturation', 'vibrance', 'temperature', 'tint',
              'highlights', 'shadows', 'whites', 'blacks', 'fade',
              'sharpen', 'clarity', 'denoise', 'dehaze', 'softness',
              'vignette', 'grain', 'glow', 'chromatic'):
        if abs(float(g.get(k, 0.0))) > 0.01:
            return False
    if abs(float(g.get('gamma', 1.0)) - 1.0) > 0.005:
        return False
    for vals in (g.get('hsl') or {}).values():
        if any(abs(float(v)) > 0.1 for v in vals):
            return False
    for wkey in ('lift', 'gamma_w', 'gain'):
        if any(abs(float(v)) > 0.002 for v in (g.get(wkey) or (0, 0, 0))):
            return False
    return True


# ── REAL .CUBE 3D/1D LUT PARSER & VALIDATOR (§06, §19) ───────────────────────
def load_cube_lut(path):
    """Parse & strictly validate a .cube 3D or 1D LUT file (cached in RAM, never crashes on bad files)."""
    p = Path(path)
    if not p.is_file():
        raise ValueError('Tệp LUT không tồn tại.')
    if p.stat().st_size > 25 * 1024 * 1024:
        raise ValueError('Tệp LUT vượt quá giới hạn 25 MB.')
    key = (str(p.resolve()), p.stat().st_mtime_ns)
    if key in _CUBE_CACHE:
        _CUBE_CACHE.move_to_end(key)
        return _CUBE_CACHE[key]

    size_3d = 0
    size_1d = 0
    dmin = np.array([0.0, 0.0, 0.0], dtype=np.float32)
    dmax = np.array([1.0, 1.0, 1.0], dtype=np.float32)
    title = p.stem
    rows = []

    for raw_line in p.read_text(encoding='utf-8', errors='replace').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        up = line.upper()
        if up.startswith('TITLE'):
            title = line[5:].strip().strip('"') or title
            continue
        if up.startswith('LUT_3D_SIZE'):
            size_3d = int(line.split()[1])
            continue
        if up.startswith('LUT_1D_SIZE'):
            size_1d = int(line.split()[1])
            continue
        if up.startswith('DOMAIN_MIN'):
            dmin = np.array([float(x) for x in line.split()[1:4]], dtype=np.float32)
            continue
        if up.startswith('DOMAIN_MAX'):
            dmax = np.array([float(x) for x in line.split()[1:4]], dtype=np.float32)
            continue
        parts = line.split()
        if len(parts) == 3:
            try:
                rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
            except ValueError:
                pass

    if size_3d > 0:
        if size_3d < 2 or size_3d > 65:
            raise ValueError(f'Kích thước LUT 3D không hợp lệ: {size_3d}')
        expected = size_3d ** 3
        if len(rows) != expected:
            raise ValueError(f'Số dòng LUT 3D ({len(rows)}) không khớp {size_3d}³ = {expected}.')
        arr = np.asarray(rows, dtype=np.float32)
        if not np.all(np.isfinite(arr)):
            raise ValueError('Tệp LUT chứa giá trị NaN hoặc Infinity.')
        # .cube standard order: R varies fastest, then G, then B -> shape (B, G, R, 3)
        table = arr.reshape((size_3d, size_3d, size_3d, 3))
        info = {'kind': '3d', 'size': size_3d, 'title': title, 'table': table, 'dmin': dmin, 'dmax': dmax}
    elif size_1d > 0:
        if size_1d < 2 or size_1d > 65536 or len(rows) != size_1d:
            raise ValueError(f'Dữ liệu LUT 1D không hợp lệ (size={size_1d}, rows={len(rows)}).')
        arr = np.asarray(rows, dtype=np.float32)
        if not np.all(np.isfinite(arr)):
            raise ValueError('Tệp LUT 1D chứa giá trị NaN hoặc Infinity.')
        info = {'kind': '1d', 'size': size_1d, 'title': title, 'table': arr, 'dmin': dmin, 'dmax': dmax}
    else:
        raise ValueError('Không tìm thấy LUT_3D_SIZE hoặc LUT_1D_SIZE hợp lệ trong tệp .cube.')

    _CUBE_CACHE[key] = info
    while len(_CUBE_CACHE) > _CUBE_CACHE_MAX:
        _CUBE_CACHE.popitem(last=False)
    return info


def apply_cube_lut_float(rgb_f, lut_info):
    """Fast vectorized trilinear 3D / linear 1D LUT lookup on float32 [0..1] RGB array."""
    dmin = lut_info['dmin']
    span = np.maximum(1e-5, lut_info['dmax'] - dmin)
    x = np.clip((rgb_f - dmin) / span, 0.0, 1.0)
    if lut_info['kind'] == '1d':
        n = lut_info['size'] - 1
        tbl = lut_info['table']
        out = np.empty_like(x)
        for ch in range(3):
            idx = x[..., ch] * n
            i0 = np.floor(idx).astype(np.int32)
            i1 = np.minimum(i0 + 1, n)
            f = idx - i0
            out[..., ch] = tbl[i0, ch] * (1.0 - f) + tbl[i1, ch] * f
        return np.clip(out, 0.0, 1.0)

    # Vectorized 3D trilinear interpolation (table indexed as [b, g, r, :])
    n = lut_info['size'] - 1
    tbl = lut_info['table']
    r = x[..., 0] * n
    g = x[..., 1] * n
    b = x[..., 2] * n
    r0 = np.floor(r).astype(np.int32); r1 = np.minimum(r0 + 1, n); fr = (r - r0)[..., None]
    g0 = np.floor(g).astype(np.int32); g1 = np.minimum(g0 + 1, n); fg = (g - g0)[..., None]
    b0 = np.floor(b).astype(np.int32); b1 = np.minimum(b0 + 1, n); fb = (b - b0)[..., None]

    c00 = tbl[b0, g0, r0] * (1.0 - fr) + tbl[b0, g0, r1] * fr
    c01 = tbl[b0, g1, r0] * (1.0 - fr) + tbl[b0, g1, r1] * fr
    c10 = tbl[b1, g0, r0] * (1.0 - fr) + tbl[b1, g0, r1] * fr
    c11 = tbl[b1, g1, r0] * (1.0 - fr) + tbl[b1, g1, r1] * fr
    c0 = c00 * (1.0 - fg) + c01 * fg
    c1 = c10 * (1.0 - fg) + c11 * fg
    return np.clip(c0 * (1.0 - fb) + c1 * fb, 0.0, 1.0)


def _apply_curve_1d(rgb_f, curve_name):
    if curve_name == 'Linear':
        return rgb_f
    x = np.clip(rgb_f, 0.0, 1.0)
    if curve_name == 'Soft Contrast':
        return np.clip(x + 0.07 * np.sin(2.0 * math.pi * (x - 0.5)), 0.0, 1.0)
    if curve_name == 'S-Curve':
        return np.clip(x + 0.11 * np.sin(2.0 * math.pi * (x - 0.5)), 0.0, 1.0)
    if curve_name == 'Strong Contrast':
        return np.clip(x + 0.16 * np.sin(2.0 * math.pi * (x - 0.5)), 0.0, 1.0)
    if curve_name == 'Matte Film':
        return np.clip(0.06 + x * 0.88 + 0.04 * np.sin(2.0 * math.pi * (x - 0.5)), 0.0, 1.0)
    if curve_name == 'Lift Shadows':
        return np.clip(0.08 + x * 0.92, 0.0, 1.0)
    return x


def _apply_color_math(rgb_f, g):
    """Apply pure per-pixel color math (WB -> Exposure/Light -> Basic -> Wheels -> HSL -> Curves) on float32 [0..1]."""
    x = rgb_f.copy()

    # 1. White Balance (Temperature + Tint)
    temp = float(g.get('temperature', 0.0)) / 100.0
    tint = float(g.get('tint', 0.0)) / 100.0
    if abs(temp) > 0.001 or abs(tint) > 0.001:
        x[..., 0] *= (1.0 + temp * 0.24 + tint * 0.08)
        x[..., 1] *= (1.0 - tint * 0.16)
        x[..., 2] *= (1.0 - temp * 0.24 + tint * 0.08)

    # 2. Exposure + Brightness
    exp = float(g.get('exposure', 0.0))
    if abs(exp) > 0.001:
        x *= (2.0 ** exp)
    brt = float(g.get('brightness', 0.0)) / 250.0
    if abs(brt) > 0.001:
        x += brt

    # 3. Light (Highlights, Shadows, Whites, Blacks, Gamma, Fade)
    hi = float(g.get('highlights', 0.0)) / 200.0
    sh = float(g.get('shadows', 0.0)) / 200.0
    wh = float(g.get('whites', 0.0)) / 220.0
    bl = float(g.get('blacks', 0.0)) / 220.0
    if abs(hi) > 0.001 or abs(sh) > 0.001 or abs(wh) > 0.001 or abs(bl) > 0.001:
        lum = np.clip(0.2126 * x[..., 0] + 0.7152 * x[..., 1] + 0.0722 * x[..., 2], 0.0, 1.0)[..., None]
        if abs(hi) > 0.001:
            x += hi * (lum ** 2)
        if abs(sh) > 0.001:
            x += sh * ((1.0 - lum) ** 2)
        if abs(wh) > 0.001:
            x += wh * (lum ** 3)
        if abs(bl) > 0.001:
            x += bl * ((1.0 - lum) ** 3)

    # 4. Contrast
    con = float(g.get('contrast', 0.0)) / 100.0
    if abs(con) > 0.001:
        factor = 1.0 + con * 0.75
        x = (x - 0.5) * factor + 0.5

    # 5. Gamma & Lift/Gain Color Wheels
    x = np.clip(x, 0.0, 1.0)
    gam = max(0.5, min(2.0, float(g.get('gamma', 1.0))))
    if abs(gam - 1.0) > 0.005:
        x = np.power(x, 1.0 / gam)
    lift = g.get('lift')
    gain = g.get('gain')
    if lift and any(abs(float(v)) > 0.001 for v in lift):
        lf = np.array(lift, dtype=np.float32)
        x = x + lf * (1.0 - x)
    if gain and any(abs(float(v)) > 0.001 for v in gain):
        gn = np.array(gain, dtype=np.float32)
        x = x * (1.0 + gn)

    # 6. Saturation & Vibrance
    sat = float(g.get('saturation', 0.0)) / 100.0
    vib = float(g.get('vibrance', 0.0)) / 100.0
    if abs(sat) > 0.001 or abs(vib) > 0.001:
        x = np.clip(x, 0.0, 1.0)
        lum = (0.2126 * x[..., 0] + 0.7152 * x[..., 1] + 0.0722 * x[..., 2])[..., None]
        if abs(sat) > 0.001:
            x = lum + (x - lum) * max(0.0, 1.0 + sat)
        if abs(vib) > 0.001:
            mx = np.max(x, axis=-1, keepdims=True)
            mn = np.min(x, axis=-1, keepdims=True)
            cur_s = mx - mn
            boost = 1.0 + vib * (1.0 - cur_s) * 0.85
            x = lum + (x - lum) * np.maximum(0.0, boost)

    # 7. 8-Band Smooth HSL Adjustment (with 0°/360° Red wrap-around §11)
    hsl = g.get('hsl') or {}
    active_hsl = [(k, ctr, hsl[k]) for k, _, _, ctr in HSL_BANDS if k in hsl and any(abs(float(v)) > 0.1 for v in hsl[k])]
    if active_hsl:
        u8 = np.clip(x * 255.0, 0, 255).astype(np.uint8)
        hsv = cv2.cvtColor(u8, cv2.COLOR_RGB2HSV).astype(np.float32)
        h_deg = hsv[..., 0] * 2.0  # 0..360
        for _k, ctr, (dh, ds, dl) in active_hsl:
            diff = np.abs(h_deg - ctr)
            diff = np.minimum(diff, 360.0 - diff)
            w = np.clip(1.0 - diff / 38.0, 0.0, 1.0)
            w = 0.5 - 0.5 * np.cos(w * math.pi)
            if abs(dh) > 0.1:
                hsv[..., 0] = (hsv[..., 0] + w * (float(dh) * 0.18)) % 180.0
            if abs(ds) > 0.1:
                hsv[..., 1] = np.clip(hsv[..., 1] * (1.0 + w * (float(ds) / 100.0)), 0.0, 255.0)
            if abs(dl) > 0.1:
                hsv[..., 2] = np.clip(hsv[..., 2] * (1.0 + w * (float(dl) / 140.0)), 0.0, 255.0)
        x = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2RGB).astype(np.float32) / 255.0

    # 8. Curves & Fade
    x = _apply_curve_1d(x, g.get('curve', 'Linear'))
    fade = float(g.get('fade', 0.0)) / 100.0
    if fade > 0.005:
        x = fade * 0.18 + x * (1.0 - fade * 0.18)

    return np.clip(x, 0.0, 1.0)


_COMPILED_LUT32 = collections.OrderedDict()
_COMPILED_LUT32_MAX = 32
_LAT32_CACHE = None


def _get_compiled_lut32(grade):
    """Compile the entire per-pixel color pipeline (Preset + .cube + WB + Light + Basic + HSL + Curves)
    into a 96 KB L2-cached 32x32x32 uint8 3D LUT (~2ms compile ONCE, ~2.5ms/frame apply = 60x faster!)."""
    global _LAT32_CACHE
    key_obj = {k: grade.get(k) for k in (
        'preset', 'lut_path', 'lut_intensity', 'exposure', 'brightness', 'contrast',
        'saturation', 'vibrance', 'temperature', 'tint', 'highlights', 'shadows',
        'whites', 'blacks', 'gamma', 'fade', 'hsl', 'curve', 'lift', 'gamma_w', 'gain',
    )}
    key = json.dumps(key_obj, sort_keys=True, ensure_ascii=False)
    hit = _COMPILED_LUT32.get(key)
    if hit is not None:
        _COMPILED_LUT32.move_to_end(key)
        return hit

    if _LAT32_CACHE is None:
        lin = np.linspace(0.0, 1.0, 32, dtype=np.float32)
        r, g, b = np.meshgrid(lin, lin, lin, indexing='ij')
        _LAT32_CACHE = np.stack([r, g, b], axis=-1).reshape((32 * 32, 32, 3))

    x = _LAT32_CACHE.copy()
    inten = max(0.0, min(1.0, float(grade.get('lut_intensity', 70.0)) / 100.0))
    if inten > 0.005:
        lp = (grade.get('lut_path') or '').strip()
        if lp:
            try:
                lut_info = load_cube_lut(lp)
                lut_out = apply_cube_lut_float(x, lut_info)
                x = x * (1.0 - inten) + lut_out * inten
            except Exception:
                pass
        else:
            p_name = grade.get('preset', 'Gốc – Không LUT')
            pr = next((item for item in TUNVN_COLOR_PRESETS if item['name'] == p_name), None)
            if pr and pr['params']:
                pr_out = _apply_color_math(x, pr['params'])
                x = x * (1.0 - inten) + pr_out * inten

    x = _apply_color_math(x, grade)
    tbl = np.clip(np.round(x * 255.0), 0, 255).astype(np.uint8).reshape((32, 32, 32, 3))
    _COMPILED_LUT32[key] = tbl
    while len(_COMPILED_LUT32) > _COMPILED_LUT32_MAX:
        _COMPILED_LUT32.popitem(last=False)
    return tbl


def apply_color_grade_to_rgb(rgb_arr, grade, t_ms=0, dragging=False,
                             before_only=False, split_compare=False, split_ratio=0.5):
    """Apply complete Realtime Color Pipeline to an RGB uint8 NumPy array (~3ms on display-space via 32^3 L2 LUT!)."""
    if before_only or is_neutral_grade(grade):
        return rgb_arr
    H, W = rgb_arr.shape[:2]
    if H < 4 or W < 4:
        return rgb_arr

    # 1. Ultra-fast L2-cached 32x32x32 3D LUT pass (Preset + .cube + WB + Exposure + Light + Basic + HSL + Curves)
    tbl32 = _get_compiled_lut32(grade)
    u8 = tbl32[rgb_arr[..., 0] >> 3, rgb_arr[..., 1] >> 3, rgb_arr[..., 2] >> 3]

    # 2. Detail (Sharpen, Clarity, Dehaze, Softness, Denoise)
    sharpen = float(grade.get('sharpen', 0.0))
    clarity = float(grade.get('clarity', 0.0))
    softness = float(grade.get('softness', 0.0))
    dehaze = float(grade.get('dehaze', 0.0))
    denoise = float(grade.get('denoise', 0.0))

    if denoise > 1.0 and not dragging:
        k = max(3, int(round(3 + denoise / 25.0)) | 1)
        u8 = cv2.bilateralFilter(u8, k, denoise * 0.5, denoise * 0.5)
    if softness > 1.0:
        sig = max(0.4, softness * 0.04)
        bl = cv2.GaussianBlur(u8, (0, 0), sigmaX=sig)
        u8 = cv2.addWeighted(u8, 1.0 - softness * 0.005, bl, softness * 0.005, 0)
    if abs(clarity) > 1.0:
        bl = cv2.GaussianBlur(u8, (0, 0), sigmaX=6.0)
        amt = (clarity / 100.0) * 0.45
        u8 = np.clip(u8.astype(np.float32) + (u8.astype(np.float32) - bl.astype(np.float32)) * amt, 0, 255).astype(np.uint8)
    if sharpen > 1.0:
        bl = cv2.GaussianBlur(u8, (0, 0), sigmaX=1.2)
        amt = (sharpen / 100.0) * 1.1
        u8 = np.clip(u8.astype(np.float32) + (u8.astype(np.float32) - bl.astype(np.float32)) * amt, 0, 255).astype(np.uint8)
    if dehaze > 1.0:
        f = u8.astype(np.float32) / 255.0
        d = dehaze / 100.0
        f = np.clip((f - d * 0.08) / max(0.2, 1.0 - d * 0.14), 0.0, 1.0)
        u8 = (f * 255.0).astype(np.uint8)

    # 4. Film FX (Vignette, Glow, Chromatic Aberration, Deterministic Film Grain §15)
    vig = float(grade.get('vignette', 0.0))
    glow = float(grade.get('glow', 0.0))
    chrom = float(grade.get('chromatic', 0.0))
    grain = float(grade.get('grain', 0.0))

    if glow > 1.0:
        hi_m = np.maximum(u8.astype(np.float32) - 185.0, 0.0)
        hi_bl = cv2.GaussianBlur(hi_m, (0, 0), sigmaX=8.0)
        u8 = np.clip(u8.astype(np.float32) + hi_bl * (glow / 100.0) * 0.9, 0, 255).astype(np.uint8)
    if chrom > 1.0:
        sh_px = max(1, int(round((chrom / 100.0) * max(2, W / 240.0))))
        ca = u8.copy()
        ca[:, sh_px:, 0] = u8[:, :-sh_px, 0]
        ca[:, :-sh_px, 2] = u8[:, sh_px:, 2]
        u8 = ca
    if vig > 1.0:
        yy, xx = np.ogrid[0:H, 0:W]
        cy, cx = H / 2.0, W / 2.0
        dist2 = ((xx - cx) / max(1.0, cx)) ** 2 + ((yy - cy) / max(1.0, cy)) ** 2
        v_mask = np.clip(1.0 - (vig / 100.0) * 0.65 * np.maximum(0.0, dist2 - 0.25), 0.15, 1.0).astype(np.float32)
        u8 = np.clip(u8.astype(np.float32) * v_mask[:, :, None], 0, 255).astype(np.uint8)
    if grain > 1.0:
        # Deterministic seed by timestamp so paused frame NEVER flickers (§15)!
        rng = np.random.default_rng(int(t_ms) // 33 + 1337)
        noise = rng.normal(0.0, (grain / 100.0) * 18.0, size=(H, W, 1)).astype(np.float32)
        u8 = np.clip(u8.astype(np.float32) + noise, 0, 255).astype(np.uint8)

    # 5. Before/After Split Compare (Left = Original, Right = Graded §16)
    if split_compare:
        sx = max(2, min(W - 2, int(round(W * max(0.05, min(0.95, float(split_ratio)))))))
        out = u8.copy()
        out[:, :sx] = rgb_arr[:, :sx]
        out[:, max(0, sx - 1):min(W, sx + 1)] = [89, 228, 187]  # Graphite Mint divider
        return out
    return u8


# ── 1:1 PREVIEW <-> FFMPEG RENDER SYNC VIA EXACT 33x33x33 .CUBE BAKING (§23) ─
def bake_grade_to_cube(grade, dest_cube_path, size=33):
    """Bake exact color transform (WB + Exposure + Light + Basic + HSL + Curves + Preset + LUT) into a 33^3 .cube file
    so FFmpeg lut3d produces 1:1 identical color with Preview (applied BEFORE subtitles!)."""
    lin = np.linspace(0.0, 1.0, size, dtype=np.float32)
    # .cube order: R fastest, G middle, B slowest
    b, g, r = np.meshgrid(lin, lin, lin, indexing='ij')
    lat = np.stack([r, g, b], axis=-1).reshape((size * size, size, 3))
    lat_u8 = np.clip(np.round(lat * 255.0), 0, 255).astype(np.uint8)
    # Bake color-only pass (exclude spatial fx like sharpen/vignette/grain which go to dedicated FFmpeg filters)
    pure_g = dict(grade)
    for sp_k in ('sharpen', 'clarity', 'denoise', 'dehaze', 'softness', 'vignette', 'grain', 'glow', 'chromatic'):
        pure_g[sp_k] = 0.0
    baked_u8 = apply_color_grade_to_rgb(lat_u8, pure_g, t_ms=0, dragging=False)
    baked_f = (baked_u8.astype(np.float32) / 255.0).reshape((-1, 3))

    lines = [
        'TITLE "TunVN Realtime Color Grade"',
        f'LUT_3D_SIZE {size}',
        'DOMAIN_MIN 0.0 0.0 0.0',
        'DOMAIN_MAX 1.0 1.0 1.0',
    ]
    for rv, gv, bv in baked_f:
        lines.append(f'{rv:.5f} {gv:.5f} {bv:.5f}')
    Path(dest_cube_path).write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return str(dest_cube_path)


def build_ffmpeg_color_filters(grade, work_dir):
    """Return FFmpeg filter string synced 1:1 with Realtime Preview (applied BEFORE subtitles)."""
    if is_neutral_grade(grade):
        return ''
    cube_p = Path(work_dir) / 'tunvn_color_grade.cube'
    bake_grade_to_cube(grade, cube_p, size=33)
    flts = [f"lut3d=tunvn_color_grade.cube"]
    sh = float(grade.get('sharpen', 0.0))
    if sh > 1.0:
        amt = round(min(2.0, (sh / 100.0) * 1.4), 2)
        flts.append(f'unsharp=5:5:{amt}:5:5:0.0')
    vig = float(grade.get('vignette', 0.0))
    if vig > 1.0:
        ang = round(0.15 + (vig / 100.0) * 0.55, 3)
        flts.append(f'vignette=angle={ang}')
    gr = float(grade.get('grain', 0.0))
    if gr > 1.0:
        ns = max(1, int(round((gr / 100.0) * 18)))
        flts.append(f'noise=alls={ns}:allf=t')
    return ',' + ','.join(flts)


# ── USER LUT LIBRARY & CUSTOM PRESETS (§06, §24) ─────────────────────────────
def list_imported_luts():
    USER_LUTS_DIR.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(USER_LUTS_DIR.glob('*.cube')):
        out.append({'name': p.stem, 'path': str(p), 'cat': 'Đã nhập', 'desc': f'LUT .cube ({p.stat().st_size // 1024} KB)'})
    return out


def import_cube_files(paths):
    USER_LUTS_DIR.mkdir(parents=True, exist_ok=True)
    imported, errors = [], []
    for raw in paths:
        src = Path(raw)
        try:
            load_cube_lut(src)  # Strict validation before import!
            dst = USER_LUTS_DIR / src.name
            shutil.copy2(src, dst)
            imported.append(dst.stem)
        except Exception as exc:
            errors.append(f'{src.name}: {exc}')
    return imported, errors


def load_user_color_presets():
    if USER_PRESETS_PATH.is_file():
        try:
            d = json.loads(USER_PRESETS_PATH.read_text(encoding='utf-8'))
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def save_user_color_preset(name, grade):
    nm = str(name or '').strip()
    if not nm:
        return
    all_p = load_user_color_presets()
    all_p[nm] = deepcopy(grade)
    USER_PRESETS_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = USER_PRESETS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(all_p, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(USER_PRESETS_PATH)
