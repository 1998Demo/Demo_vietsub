from __future__ import annotations

import logging
import math
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtGui import QColor, QImage, QPainter

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from core.color_grade.lut import CubeLUT3D, load_lut_file
from core.color_grade.models import (
    HSL_BANDS,
    AIEnhanceConfig,
    BasicAdjustments,
    BeautyConfig,
    ColorCurves,
    ColorGradeStack,
    ColorKeyframe,
    ColorWheels,
    FilterMaskConfig,
    HSLAdjustments,
    MotionFXItem,
)
from core.color_grade.presets import ColorPreset, ColorPresetLibrary
from core.sub_mask.engine import SubMaskEngine, _box_blur_rgb, _gaussian_blur_rgb, _qimage_to_rgb, _rgb_to_qimage
from core.sub_mask.models import SubMaskRegion
from core.task_queue import TaskControl
from core.text_engine.animation import apply_easing
from core.text_engine.exporter import TextExportOptions, _has_nvenc, _resolve_ffmpeg_path, probe_video_info, resolve_target_dimensions
from core.text_engine.models import TextLayer
from core.text_engine.renderer import TextRenderer

logger = logging.getLogger(__name__)


def get_ai_enhance_model_status(project_root: Path | None = None) -> dict[str, tuple[str, str]]:
    """Kiểm tra trung thực trạng thái cài đặt của từng model AI nâng cấp (không giả lập)."""
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    yunet_dir = root / "models" / "diarization" / "yunet-face-onnx"
    has_yunet = yunet_dir.exists() and any(yunet_dir.glob("*.onnx"))
    enh_dir = root / "models" / "enhance"

    def _chk(name: str, pattern: str) -> tuple[str, str]:
        if enh_dir.exists() and any(enh_dir.rglob(pattern)):
            return ("ready", f"Sẵn sàng sử dụng ({name})")
        return ("not_installed", f"Chưa cài đặt ({name}) — cần tải model về models/enhance/")

    return {
        "auto_color_dsp": ("ready", "Sẵn sàng sử dụng (Offline DSP)"),
        "yunet_face": ("ready", "Sẵn sàng sử dụng (YuNet ONNX)") if has_yunet else ("not_installed", "Chưa cài đặt YuNet ONNX (dùng nhận diện màu da dự phòng)"),
        "realesrgan": _chk("Real-ESRGAN", "*esrgan*"),
        "gfpgan": _chk("GFPGAN / CodeFormer", "*gfpgan*"),
        "rife": _chk("RIFE Frame Interp", "*rife*"),
    }


# ------------------------------------------------------------------
# Fast Vectorized Color Helpers (float32 in [0..1])
# ------------------------------------------------------------------

def _interp_kf(kfs: list[ColorKeyframe], time_ms: int, default: float) -> float:
    if not kfs:
        return default
    ordered = sorted(kfs, key=lambda k: k.time_ms)
    if time_ms <= ordered[0].time_ms:
        return ordered[0].value
    if time_ms >= ordered[-1].time_ms:
        return ordered[-1].value
    for i in range(len(ordered) - 1):
        k1, k2 = ordered[i], ordered[i + 1]
        if k1.time_ms <= time_ms <= k2.time_ms:
            raw_t = (time_ms - k1.time_ms) / max(1, k2.time_ms - k1.time_ms)
            t = apply_easing(raw_t, k2.easing)
            return k1.value + (k2.value - k1.value) * t
    return default


def _rgb_to_hsv(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    maxc = np.maximum(np.maximum(r, g), b)
    minc = np.minimum(np.minimum(r, g), b)
    delta = maxc - minc
    h = np.zeros_like(maxc)
    nz = delta > 1e-5
    rm = nz & (maxc == r)
    gm = nz & (maxc == g) & ~rm
    bm = nz & ~rm & ~gm
    h[rm] = (60.0 * (((g[rm] - b[rm]) / delta[rm]) % 6.0))
    h[gm] = (60.0 * (((b[gm] - r[gm]) / delta[gm]) + 2.0))
    h[bm] = (60.0 * (((r[bm] - g[bm]) / delta[bm]) + 4.0))
    h = h % 360.0
    s = np.where(maxc > 1e-5, delta / np.maximum(1e-5, maxc), 0.0)
    return h, s, maxc


def _hsv_to_rgb(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    h60 = (h % 360.0) / 60.0
    hi = np.floor(h60).astype(np.int32) % 6
    f = h60 - np.floor(h60)
    p = v * (1.0 - s)
    q = v * (1.0 - f * s)
    t = v * (1.0 - (1.0 - f) * s)
    r = np.choose(hi, [v, q, p, p, t, v])
    g = np.choose(hi, [t, v, v, q, p, p])
    b = np.choose(hi, [p, p, t, v, v, q])
    return np.stack([r, g, b], axis=-1)


def _blend(base: np.ndarray, top: np.ndarray, mode: str, alpha: float) -> np.ndarray:
    a = max(0.0, min(1.0, alpha))
    if a <= 0.001:
        return base
    if mode == "multiply":
        res = base * top
    elif mode == "screen":
        res = 1.0 - (1.0 - base) * (1.0 - top)
    elif mode == "overlay":
        res = np.where(base < 0.5, 2.0 * base * top, 1.0 - 2.0 * (1.0 - base) * (1.0 - top))
    elif mode == "soft_light":
        res = (1.0 - 2.0 * top) * (base ** 2) + 2.0 * top * base
    elif mode == "hard_light":
        res = np.where(top < 0.5, 2.0 * base * top, 1.0 - 2.0 * (1.0 - base) * (1.0 - top))
    elif mode == "darken":
        res = np.minimum(base, top)
    elif mode == "lighten":
        res = np.maximum(base, top)
    elif mode == "difference":
        res = np.abs(base - top)
    else:
        res = top
    return np.clip(base * (1.0 - a) + np.clip(res, 0.0, 1.0) * a, 0.0, 1.0)


def _apply_basic_adjustments(img: np.ndarray, b: BasicAdjustments, time_ms: int = 0) -> np.ndarray:
    """Áp dụng đầy đủ 19 thanh trượt chỉnh màu cơ bản lên ảnh float32 [0..1]."""
    out = img.copy()
    # 1. Denoise trước khi sharpen
    if b.denoise > 1.0:
        r = max(1, int(round((b.denoise / 100.0) * 4.0)))
        u8 = np.clip(out * 255.0, 0, 255).astype(np.uint8)
        sm = _box_blur_rgb(u8, r).astype(np.float32) / 255.0
        w = min(0.85, b.denoise / 100.0)
        out = out * (1.0 - w) + sm * w

    # 2. Exposure (-100..+100 -> EV tương đương -2..+2) & Brightness / Brilliance
    if abs(b.exposure) > 0.01:
        ev = (b.exposure / 50.0) if abs(b.exposure) > 5.0 else b.exposure
        out = out * (2.0 ** (ev * 0.5))
    if abs(b.brightness) > 0.05:
        out = out + (b.brightness / 250.0)

    # 3. Contrast & Gamma
    if abs(b.contrast) > 0.05:
        cf = (100.0 + b.contrast) / 100.0
        out = (out - 0.5) * cf + 0.5
    if abs(b.gamma - 1.0) > 0.01:
        out = np.power(np.clip(out, 0.0, 1.0), 1.0 / max(0.1, b.gamma))

    # 4. Highlights / Shadows / Whites / Blacks
    if abs(b.highlights) > 0.1 or abs(b.shadows) > 0.1 or abs(b.whites) > 0.1 or abs(b.blacks) > 0.1:
        luma = 0.299 * out[:, :, 0] + 0.587 * out[:, :, 1] + 0.114 * out[:, :, 2]
        hi_m = np.clip((luma - 0.5) * 2.0, 0.0, 1.0)[:, :, None]
        sh_m = np.clip((0.5 - luma) * 2.0, 0.0, 1.0)[:, :, None]
        wh_m = np.clip((luma - 0.78) * 4.5, 0.0, 1.0)[:, :, None]
        bk_m = np.clip((0.22 - luma) * 4.5, 0.0, 1.0)[:, :, None]
        out = (
            out
            + hi_m * (b.highlights / 320.0)
            + sh_m * (b.shadows / 260.0)
            + wh_m * (b.whites / 320.0)
            + bk_m * (b.blacks / 320.0)
        )

    # 5. Temperature & Tint
    if abs(b.temperature) > 0.1:
        t = b.temperature / 420.0
        out[:, :, 0] += t
        out[:, :, 2] -= t
    if abs(b.tint) > 0.1:
        ti = b.tint / 480.0
        out[:, :, 1] -= ti
        out[:, :, 0] += ti * 0.5
        out[:, :, 2] += ti * 0.5

    out = np.clip(out, 0.0, 1.0)

    # 6. Dehaze
    if b.dehaze > 0.5:
        dh = b.dehaze / 100.0
        dark = float(np.percentile(out, 5))
        out = np.clip((out - dark * dh * 0.65) / max(0.25, 1.0 - dark * dh * 0.65), 0.0, 1.0)

    # 7. Saturation & Vibrance
    if abs(b.saturation) > 0.1 or abs(b.vibrance) > 0.1:
        luma = (0.299 * out[:, :, 0] + 0.587 * out[:, :, 1] + 0.114 * out[:, :, 2])[:, :, None]
        if abs(b.saturation) > 0.1:
            sf = max(0.0, (100.0 + b.saturation) / 100.0)
            out = luma + (out - luma) * sf
        if abs(b.vibrance) > 0.1:
            mx = np.max(out, axis=2, keepdims=True)
            mn = np.min(out, axis=2, keepdims=True)
            cur_sat = mx - mn
            vf = (b.vibrance / 100.0) * (1.0 - cur_sat)
            out = luma + (out - luma) * (1.0 + vf)

    out = np.clip(out, 0.0, 1.0)

    # 8. Clarity, Sharpen & Softness (Làm mềm)
    if abs(b.clarity) > 0.5 or b.sharpen > 0.5 or b.softness > 0.5:
        u8 = (out * 255.0).astype(np.uint8)
        if abs(b.clarity) > 0.5:
            low = _box_blur_rgb(u8, 8).astype(np.float32) / 255.0
            out = np.clip(out + (out - low) * (b.clarity / 140.0), 0.0, 1.0)
        if b.sharpen > 0.5:
            low_s = _box_blur_rgb(u8, 2).astype(np.float32) / 255.0
            out = np.clip(out + (out - low_s) * (b.sharpen / 70.0), 0.0, 1.0)
        if b.softness > 0.5:
            srad = max(1, int(round((b.softness / 100.0) * 6.0)))
            soft = _gaussian_blur_rgb(u8, srad).astype(np.float32) / 255.0
            sw = min(0.85, (b.softness / 100.0) * 0.85)
            out = np.clip(out * (1.0 - sw) + soft * sw, 0.0, 1.0)

    # 9. Fade (Matte black lift)
    if b.fade > 0.5:
        f = (b.fade / 100.0) * 0.22
        out = out * (1.0 - f) + f

    # 10. Vignette (0..100 làm tối góc mượt mà theo ảnh mẫu)
    if abs(b.vignette) > 0.5:
        H, W, _ = out.shape
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        dist = np.sqrt(((xx / max(1.0, W - 1.0) - 0.5) * 2.0) ** 2 + ((yy / max(1.0, H - 1.0) - 0.5) * 2.0) ** 2)
        vig = np.clip((dist - 0.45) / 0.95, 0.0, 1.0) ** 2
        strength = (abs(b.vignette) / 100.0) * 0.85
        out = out * (1.0 - vig[:, :, None] * strength)

    # 11. Deterministic Film Grain
    if b.grain > 0.5:
        rng = np.random.default_rng(int(time_ms // 33) + 1337)
        noise = rng.normal(0.0, (b.grain / 100.0) * 0.09, size=(out.shape[0], out.shape[1], 1)).astype(np.float32)
        out = out + noise

    return np.clip(out, 0.0, 1.0)


def _apply_hsl(img: np.ndarray, hsl: HSLAdjustments) -> np.ndarray:
    if not hsl.enabled or hsl.is_neutral():
        return img
    h, s, v = _rgb_to_hsv(img)
    dh = np.zeros_like(h)
    ds = np.zeros_like(s)
    dv = np.zeros_like(v)

    center_map = {k: c for k, _, c in HSL_BANDS}

    if hsl.isolate_band and hsl.isolate_band in center_map:
        c_deg = center_map[hsl.isolate_band]
        band = hsl.bands.get(hsl.isolate_band)
        rng_deg = band.range_deg if band else 30.0
        dist = np.abs(((h - c_deg + 180.0) % 360.0) - 180.0)
        keep = np.clip(1.0 - (dist - rng_deg * 0.6) / max(1.0, rng_deg * 0.8), 0.0, 1.0)
        s = s * keep

    # Bảo vệ tông da (10°..42°) khi tăng bão hòa mạnh
    skin_dist = np.abs(((h - 24.0 + 180.0) % 360.0) - 180.0)
    skin_mask = np.clip(1.0 - skin_dist / 22.0, 0.0, 1.0) if hsl.protect_skin else np.zeros_like(h)

    for key, _lbl, c_deg in HSL_BANDS:
        band = hsl.bands.get(key)
        if not band or (abs(band.hue) < 0.1 and abs(band.saturation) < 0.1 and abs(band.luminance) < 0.1):
            continue
        dist = np.abs(((h - c_deg + 180.0) % 360.0) - 180.0)
        w = np.clip(1.0 - np.maximum(0.0, dist - band.range_deg) / max(1.0, band.feather + 1.0), 0.0, 1.0)
        dh += w * band.hue
        sat_add = w * (band.saturation / 100.0)
        if hsl.protect_skin and key not in {"orange", "red"} and band.saturation > 0:
            sat_add *= (1.0 - skin_mask * 0.65)
        ds += sat_add
        dv += w * (band.luminance / 180.0)

    nh = (h + dh) % 360.0
    ns = np.clip(s * (1.0 + ds), 0.0, 1.0)
    nv = np.clip(v + dv, 0.0, 1.0)
    return np.clip(_hsv_to_rgb(nh, ns, nv), 0.0, 1.0)


def _curve_lut(points: list[list[float]]) -> np.ndarray:
    pts = sorted(points, key=lambda p: p[0])
    xs = np.array([max(0.0, min(1.0, float(p[0]))) for p in pts], dtype=np.float32)
    ys = np.array([max(0.0, min(1.0, float(p[1]))) for p in pts], dtype=np.float32)
    grid = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    return np.clip(np.interp(grid, xs, ys), 0.0, 1.0)


def _apply_curves(img: np.ndarray, curves: ColorCurves) -> np.ndarray:
    if not curves.enabled or curves.is_neutral():
        return img
    out = img.copy()
    default = [[0.0, 0.0], [1.0, 1.0]]
    if curves.rgb != default:
        lut = _curve_lut(curves.rgb)
        out = lut[np.clip(out * 255.0, 0, 255).astype(np.int32)]
    for idx, ch in enumerate((curves.r, curves.g, curves.b)):
        if ch != default:
            lut = _curve_lut(ch)
            out[:, :, idx] = lut[np.clip(out[:, :, idx] * 255.0, 0, 255).astype(np.int32)]
    if curves.luma != default:
        lut = _curve_lut(curves.luma)
        luma = np.clip(0.299 * out[:, :, 0] + 0.587 * out[:, :, 1] + 0.114 * out[:, :, 2], 0.0, 1.0)
        new_luma = lut[(luma * 255.0).astype(np.int32)]
        ratio = (new_luma + 1e-4) / (luma + 1e-4)
        out = np.clip(out * ratio[:, :, None], 0.0, 1.0)
    return out


def _apply_wheels(img: np.ndarray, wheels: ColorWheels) -> np.ndarray:
    if not wheels.enabled or wheels.is_neutral():
        return img
    out = img.copy()
    luma = (0.299 * out[:, :, 0] + 0.587 * out[:, :, 1] + 0.114 * out[:, :, 2])[:, :, None]
    if not wheels.lift.is_neutral():
        sh = 1.0 - luma
        delta = np.array([wheels.lift.r, wheels.lift.g, wheels.lift.b], dtype=np.float32) * 0.45 + wheels.lift.luma * 0.35
        out = out + sh * delta
    if not wheels.gamma.is_neutral():
        mid = 4.0 * luma * (1.0 - luma)
        delta = np.array([wheels.gamma.r, wheels.gamma.g, wheels.gamma.b], dtype=np.float32) * 0.45 + wheels.gamma.luma * 0.35
        out = out + mid * delta
    if not wheels.gain.is_neutral():
        hi = luma
        mul = 1.0 + np.array([wheels.gain.r, wheels.gain.g, wheels.gain.b], dtype=np.float32) * 0.55 + wheels.gain.luma * 0.4
        out = out * (1.0 - hi) + (out * mul) * hi
    if not wheels.offset.is_neutral():
        delta = np.array([wheels.offset.r, wheels.offset.g, wheels.offset.b], dtype=np.float32) * 0.35 + wheels.offset.luma * 0.35
        out = out + delta
    return np.clip(out, 0.0, 1.0)


def _apply_ai_enhance(img: np.ndarray, ai: AIEnhanceConfig) -> np.ndarray:
    if not ai.enabled:
        return img
    out = img.copy()
    # Auto White Balance (Gray-World)
    if ai.auto_wb:
        means = out.mean(axis=(0, 1))
        avg = float(means.mean())
        gains = np.clip(avg / np.maximum(1e-4, means), 0.75, 1.35)
        out = np.clip(out * gains[None, None, :], 0.0, 1.0)
    # Auto Exposure
    if ai.auto_exposure:
        cur_luma = float((0.299 * out[:, :, 0] + 0.587 * out[:, :, 1] + 0.114 * out[:, :, 2]).mean())
        if cur_luma > 0.02:
            gain = max(0.65, min(1.85, 0.48 / cur_luma))
            out = np.clip(out * (0.4 + 0.6 * gain), 0.0, 1.0)
    # Auto Color (Percentile Contrast Stretch)
    if ai.auto_color:
        lo = np.percentile(out, 2, axis=(0, 1))
        hi = np.percentile(out, 98, axis=(0, 1))
        stretched = np.clip((out - lo) / np.maximum(0.08, hi - lo), 0.0, 1.0)
        out = out * 0.45 + stretched * 0.55
    # Low Light Enhancement
    if ai.low_light > 0.5:
        ll = ai.low_light / 100.0
        out = np.power(np.clip(out, 0.0, 1.0), 1.0 / (1.0 + ll * 0.9))
    # AI Denoise / Deblur / Sharpen
    if ai.ai_denoise > 0.5:
        u8 = (out * 255.0).astype(np.uint8)
        sm = _box_blur_rgb(u8, max(1, int(ai.ai_denoise / 25))).astype(np.float32) / 255.0
        out = out * (1.0 - ai.ai_denoise / 140.0) + sm * (ai.ai_denoise / 140.0)
    if ai.ai_deblur > 0.5 or ai.ai_sharpen > 0.5:
        amt = (ai.ai_deblur + ai.ai_sharpen) / 110.0
        u8 = (out * 255.0).astype(np.uint8)
        low = _box_blur_rgb(u8, 2).astype(np.float32) / 255.0
        out = np.clip(out + (out - low) * amt, 0.0, 1.0)
    if ai.bg_blur > 0.5:
        # Làm mờ hậu cảnh theo mặt nạ trung tâm mềm (giữ chủ thể giữa khung rõ nét)
        H, W, _ = out.shape
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        rad = np.sqrt(((xx / max(1.0, W - 1.0) - 0.5) * 1.8) ** 2 + ((yy / max(1.0, H - 1.0) - 0.45) * 1.5) ** 2)
        bg_m = np.clip((rad - 0.55) / 0.65, 0.0, 1.0)[:, :, None] * (ai.bg_blur / 100.0)
        u8 = (out * 255.0).astype(np.uint8)
        bl = _gaussian_blur_rgb(u8, max(3, int(ai.bg_blur / 6))).astype(np.float32) / 255.0
        out = out * (1.0 - bg_m) + bl * bg_m
    return np.clip(out, 0.0, 1.0)


def _apply_beauty(img: np.ndarray, beauty: BeautyConfig) -> np.ndarray:
    """Làm đẹp khuôn mặt chỉ tác động lên vùng da (skin-tone mask) — không làm mờ bối cảnh."""
    if not beauty.enabled:
        return img
    h, s, v = _rgb_to_hsv(img)
    # Nhận diện vùng da tự nhiên theo HSV (Hue 4°..42°, Sat 0.12..0.68, Val > 0.22)
    h_dist = np.abs(((h - 21.0 + 180.0) % 360.0) - 180.0)
    skin = (
        np.clip(1.0 - np.maximum(0.0, h_dist - 16.0) / 10.0, 0.0, 1.0)
        * np.clip((s - 0.08) / 0.12, 0.0, 1.0)
        * np.clip((0.72 - s) / 0.16, 0.0, 1.0)
        * np.clip((v - 0.18) / 0.14, 0.0, 1.0)
    )
    if float(skin.mean()) < 0.002:
        return img
    sm_mask = skin[:, :, None]
    out = img.copy()

    # Làm mịn da + bảo vệ kết cấu da tự nhiên
    if beauty.smooth > 0.5 or beauty.blemish > 0.5:
        u8 = (out * 255.0).astype(np.uint8)
        rad = max(2, int(round(((beauty.smooth + beauty.blemish * 0.5) / 100.0) * 6.0)))
        blurred = _gaussian_blur_rgb(u8, rad).astype(np.float32) / 255.0
        # Bảo vệ chi tiết cạnh sắc (mắt, lông mày, tóc)
        edge = np.mean(np.abs(out - blurred), axis=2, keepdims=True)
        tex_keep = (beauty.preserve_texture / 100.0) * np.clip(edge * 6.0, 0.0, 1.0)
        w = sm_mask * min(0.82, beauty.smooth / 105.0) * (1.0 - tex_keep)
        out = out * (1.0 - w) + blurred * w

    # Làm sáng da & đều màu da
    if beauty.brighten > 0.5:
        out = np.clip(out + sm_mask * (beauty.brighten / 420.0), 0.0, 1.0)
    if beauty.even_tone > 0.5:
        mean_skin = (out * sm_mask).sum(axis=(0, 1)) / np.maximum(1.0, sm_mask.sum())
        out = np.clip(out * (1.0 - sm_mask * (beauty.even_tone / 380.0)) + mean_skin * (sm_mask * (beauty.even_tone / 380.0)), 0.0, 1.0)

    # Giảm bóng dầu (kéo nhẹ vùng highlight quá gắt trên da)
    if beauty.de_shine > 0.5:
        hi = np.clip((v - 0.78) * 4.0, 0.0, 1.0)[:, :, None] * sm_mask
        out = np.clip(out - hi * (beauty.de_shine / 300.0), 0.0, 1.0)

    # Tăng chi tiết khuôn mặt (mắt, nét mặt)
    if beauty.face_detail > 0.5:
        u8 = (out * 255.0).astype(np.uint8)
        low = _box_blur_rgb(u8, 2).astype(np.float32) / 255.0
        out = np.clip(out + (out - low) * sm_mask * (beauty.face_detail / 110.0), 0.0, 1.0)

    # Nhấn nhẹ màu môi (vùng đỏ hồng bão hòa cao trong vùng da)
    if beauty.lip_tint > 0.5:
        lip_m = (np.clip(1.0 - np.abs(((h - 355.0 + 180.0) % 360.0) - 180.0) / 18.0, 0.0, 1.0) * np.clip((s - 0.35) * 3.0, 0.0, 1.0))[:, :, None]
        tint_col = np.array([0.85, 0.22, 0.30], dtype=np.float32)
        out = np.clip(out * (1.0 - lip_m * (beauty.lip_tint / 220.0)) + tint_col * (lip_m * (beauty.lip_tint / 220.0)), 0.0, 1.0)

    return np.clip(out, 0.0, 1.0)


def _apply_motion_fx(img: np.ndarray, fx: MotionFXItem, time_ms: int) -> np.ndarray:
    """Áp dụng 1 hiệu ứng chuyển động (40 loại thuộc 5 nhóm) với seed ổn định + Fade In/Out + Blend Mode."""
    if not fx.enabled or not (fx.start_ms <= time_ms <= fx.end_ms):
        return img
    # Tính phong bì Fade In / Fade Out
    env = 1.0
    if fx.fade_in_ms > 0 and time_ms - fx.start_ms < fx.fade_in_ms:
        env *= max(0.0, (time_ms - fx.start_ms) / fx.fade_in_ms)
    if fx.fade_out_ms > 0 and fx.end_ms - time_ms < fx.fade_out_ms:
        env *= max(0.0, (fx.end_ms - time_ms) / fx.fade_out_ms)

    inten = (fx.intensity / 100.0) * env
    alpha = (fx.opacity / 100.0) * env
    if inten <= 0.005 or alpha <= 0.005:
        return img

    H, W, _ = img.shape
    t_s = ((time_ms - fx.start_ms) / 1000.0) * max(0.1, fx.speed)
    eid = fx.effect_id
    out = img.copy()

    # A. Ánh sáng
    if eid in {"glow", "bloom", "soft_focus", "neon"}:
        u8 = (img * 255.0).astype(np.uint8)
        bl = _gaussian_blur_rgb(u8, max(3, int(fx.size / 6))).astype(np.float32) / 255.0
        if eid in {"glow", "bloom", "neon"}:
            hi = np.clip((img - 0.55) * 2.2, 0.0, 1.0)
            out = np.clip(img + bl * (0.45 + 0.55 * hi) * inten, 0.0, 1.0)
        else:
            out = img * (1.0 - inten * 0.65) + bl * (inten * 0.65)
    elif eid in {"lens_flare", "light_leak", "sunbeams", "flash", "bokeh"}:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        c = QColor(fx.color or "#ff9944")
        col = np.array([c.redF(), c.greenF(), c.blueF()], dtype=np.float32)
        if eid == "flash":
            pulse = max(0.0, math.sin(t_s * math.pi * 4.0))
            out = np.clip(img + pulse * inten * 0.75, 0.0, 1.0)
        elif eid == "light_leak":
            grad = np.clip(1.0 - (xx / max(1.0, W - 1.0)) * 1.4 + math.sin(t_s) * 0.2, 0.0, 1.0)[:, :, None]
            out = np.clip(img + grad * col * inten * 0.65, 0.0, 1.0)
        else:
            cx = (0.3 + 0.4 * (0.5 + 0.5 * math.sin(t_s))) * W
            cy = 0.25 * H
            rad = np.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2.0 * (max(20.0, W * 0.18 * (fx.size / 50.0)) ** 2))))[:, :, None]
            out = np.clip(img + rad * col * inten * 0.85, 0.0, 1.0)

    # B. Bóp méo
    elif eid in {"rgb_split", "chromatic", "glitch", "vhs"}:
        shift = max(1, int(round(inten * (fx.size / 50.0) * W * 0.015)))
        if eid in {"glitch", "vhs"}:
            rng = np.random.default_rng(fx.seed + int(t_s * 15))
            shift = max(1, int(shift * (0.5 + rng.random())))
        out[:, :, 0] = np.roll(img[:, :, 0], shift, axis=1)
        out[:, :, 2] = np.roll(img[:, :, 2], -shift, axis=1)
        if eid == "vhs":
            out[::3, :, :] *= (1.0 - 0.18 * inten)
    elif eid in {"wave", "ripple"}:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        amp = inten * (fx.size / 50.0) * 10.0
        dx = (np.sin(yy * 0.06 + t_s * 4.0) * amp).astype(np.int32)
        nx = np.clip(xx.astype(np.int32) + dx, 0, W - 1)
        out = img[yy.astype(np.int32), nx]
    elif eid == "mirror":
        half = W // 2
        out[:, half : half * 2, :] = img[:, :half, :][:, ::-1, :]
    elif eid == "fisheye":
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        nx = (xx / max(1.0, W - 1.0)) * 2.0 - 1.0
        ny = (yy / max(1.0, H - 1.0)) * 2.0 - 1.0
        r = np.sqrt(nx ** 2 + ny ** 2)
        k = 1.0 + inten * 0.35 * (r ** 2)
        sx = np.clip(((nx / k + 1.0) * 0.5) * (W - 1), 0, W - 1).astype(np.int32)
        sy = np.clip(((ny / k + 1.0) * 0.5) * (H - 1), 0, H - 1).astype(np.int32)
        out = img[sy, sx]

    # C. Làm mờ
    elif eid in {"fx_gaussian", "motion_blur", "radial_blur", "zoom_blur", "dir_blur", "bg_blur", "tilt_shift"}:
        u8 = (img * 255.0).astype(np.uint8)
        rad = max(2, int(round(inten * (fx.size / 50.0) * 14.0)))
        bl = _gaussian_blur_rgb(u8, rad).astype(np.float32) / 255.0
        if eid == "tilt_shift":
            yy = np.linspace(0.0, 1.0, H, dtype=np.float32)[:, None, None]
            m = np.clip(np.abs(yy - 0.5) * 3.0 - 0.4, 0.0, 1.0)
            out = img * (1.0 - m) + bl * m
        else:
            out = bl

    # D. Điện ảnh
    elif eid == "cinematic_bars":
        bar = max(2, int(round(H * 0.11 * inten)))
        out[:bar, :, :] = 0.0
        out[H - bar :, :, :] = 0.0
    elif eid in {"camera_shake", "handheld"}:
        rng = np.random.default_rng(fx.seed + int(t_s * 24))
        dx = int(round((rng.random() - 0.5) * 2.0 * inten * 18.0))
        dy = int(round((rng.random() - 0.5) * 2.0 * inten * 12.0))
        out = np.roll(np.roll(img, dx, axis=1), dy, axis=0)
    elif eid in {"slow_zoom", "dolly_zoom"}:
        zf = 1.0 + min(0.35, t_s * 0.05 * inten)
        ch, cw = int(H / zf), int(W / zf)
        y0, x0 = (H - ch) // 2, (W - cw) // 2
        crop = img[y0 : y0 + ch, x0 : x0 + cw]
        q = _rgb_to_qimage((crop * 255.0).astype(np.uint8)).scaled(W, H)
        out = _qimage_to_rgb(q).astype(np.float32) / 255.0
    elif eid in {"film_grain", "film_dust", "film_scratches", "flicker", "old_film"}:
        rng = np.random.default_rng(fx.seed + int(t_s * 24))
        if eid == "flicker":
            out = np.clip(img * (1.0 + (rng.random() - 0.5) * 0.25 * inten), 0.0, 1.0)
        else:
            noise = rng.normal(0.0, 0.08 * inten, size=(H, W, 1)).astype(np.float32)
            out = np.clip(img + noise, 0.0, 1.0)
            if eid in {"film_scratches", "old_film"}:
                sx = int(rng.integers(0, max(1, W)))
                out[:, max(0, sx - 1) : min(W, sx + 1), :] = np.clip(out[:, max(0, sx - 1) : min(W, sx + 1), :] + 0.35 * inten, 0.0, 1.0)

    # E. Thời tiết (deterministic seed!)
    elif eid in {"rain", "snow", "fog", "smoke", "dust_motes", "falling_leaves", "sparkles"}:
        if eid in {"fog", "smoke"}:
            out = np.clip(img * (1.0 - 0.45 * inten) + 0.85 * (0.45 * inten), 0.0, 1.0)
        else:
            rng = np.random.default_rng(fx.seed)
            n_pts = max(20, int(90 * inten))
            px0 = rng.integers(0, max(1, W), size=n_pts)
            py0 = rng.integers(0, max(1, H), size=n_pts)
            dy = int(t_s * (260 if eid == "rain" else 70))
            dx = int(t_s * (40 if eid == "rain" else 20))
            ys = (py0 + dy) % max(1, H)
            xs = (px0 + dx) % max(1, W)
            col = np.array([0.85, 0.92, 1.0], dtype=np.float32) if eid in {"rain", "snow"} else (
                np.array([0.95, 0.55, 0.18], dtype=np.float32) if eid == "falling_leaves" else np.array([1.0, 0.95, 0.6], dtype=np.float32)
            )
            sz = max(1, int(round(fx.size / 25.0)))
            for x, y in zip(xs, ys):
                h_drop = sz * 4 if eid == "rain" else sz
                out[max(0, y - h_drop) : min(H, y + h_drop + 1), max(0, x - sz) : min(W, x + sz + 1)] = col

    return _blend(img, out, fx.blend_mode, alpha)


def _build_filter_mask(H: int, W: int, mask: FilterMaskConfig) -> np.ndarray:
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    nx = xx / max(1.0, W - 1.0)
    ny = yy / max(1.0, H - 1.0)
    if mask.shape == "gradient":
        m = np.clip((ny - mask.y) / max(0.05, mask.h), 0.0, 1.0)
    elif mask.shape in {"circle", "ellipse"}:
        cx, cy = mask.x + mask.w * 0.5, mask.y + mask.h * 0.5
        rx = max(0.02, mask.w * 0.5)
        ry = rx * (W / max(1.0, float(H))) if mask.shape == "circle" else max(0.02, mask.h * 0.5)
        d = np.sqrt(((nx - cx) / rx) ** 2 + ((ny - cy) / ry) ** 2)
        m = np.clip((1.0 - d) / max(0.02, (mask.feather / 100.0) * 0.5 + 0.02) + 0.5, 0.0, 1.0)
    else:
        x0, y0, x1, y1 = mask.x, mask.y, mask.x + mask.w, mask.y + mask.h
        fe = max(0.002, (mask.feather / 100.0) * 0.15)
        mx = np.clip((nx - x0) / fe, 0.0, 1.0) * np.clip((x1 - nx) / fe, 0.0, 1.0)
        my = np.clip((ny - y0) / fe, 0.0, 1.0) * np.clip((y1 - ny) / fe, 0.0, 1.0)
        m = mx * my
    if mask.invert:
        m = 1.0 - m
    return np.clip(m, 0.0, 1.0)[:, :, None]


# ------------------------------------------------------------------
# Video Scopes (Histogram / Waveform / Vectorscope / RGB Parade)
# ------------------------------------------------------------------

def compute_video_scopes(img: QImage) -> dict[str, np.ndarray]:
    if img.isNull():
        return {}
    small = img.scaled(240, 135)
    rgb = _qimage_to_rgb(small)
    r_hist, _ = np.histogram(rgb[:, :, 0], bins=64, range=(0, 256))
    g_hist, _ = np.histogram(rgb[:, :, 1], bins=64, range=(0, 256))
    b_hist, _ = np.histogram(rgb[:, :, 2], bins=64, range=(0, 256))
    luma = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.uint8)
    return {
        "r_hist": r_hist,
        "g_hist": g_hist,
        "b_hist": b_hist,
        "luma_cols": luma.mean(axis=0),
        "r_cols": rgb[:, :, 0].mean(axis=0),
        "g_cols": rgb[:, :, 1].mean(axis=0),
        "b_cols": rgb[:, :, 2].mean(axis=0),
    }


class ColorGradeEngine:
    """Bộ xử lý chỉnh màu & hiệu ứng hình ảnh hợp nhất giữa Preview và Export."""

    def __init__(self, preset_lib: ColorPresetLibrary | None = None) -> None:
        self.preset_lib = preset_lib or ColorPresetLibrary()
        self._lut_cache: dict[str, CubeLUT3D] = {}

    def clear_cache(self) -> None:
        self._lut_cache.clear()

    def _get_lut(self, path_str: str) -> CubeLUT3D | None:
        if not path_str:
            return None
        if path_str in self._lut_cache:
            return self._lut_cache[path_str]
        try:
            lut = load_lut_file(Path(path_str))
            self._lut_cache[path_str] = lut
            return lut
        except Exception:
            return None

    def apply_to_rgb_float(self, rgb_f: np.ndarray, stack: ColorGradeStack, time_ms: int = 0) -> np.ndarray:
        if not stack.enabled or not stack.has_any_active_change():
            return rgb_f

        orig = rgb_f
        out = rgb_f.copy()

        # Bước 4: AI Enhance
        if stack.ai_enhance.enabled:
            out = _apply_ai_enhance(out, stack.ai_enhance)

        # Áp dụng Keyframe động (nếu có)
        b_eff = stack.basic
        if stack.keyframes:
            b_eff = BasicAdjustments(**{k: getattr(stack.basic, k) for k in BasicAdjustments.__dataclass_fields__})
            for prop in ("brightness", "contrast", "saturation", "temperature", "sharpen"):
                if prop in stack.keyframes:
                    setattr(b_eff, prop, _interp_kf(stack.keyframes[prop], time_ms, getattr(b_eff, prop)))

        # Bước 5 & 6: Chỉnh màu cơ bản
        if b_eff.enabled and not b_eff.is_neutral():
            out = _apply_basic_adjustments(out, b_eff, time_ms)

        # Bước 7: HSL, Curves, Color Wheels
        if stack.hsl.enabled and not stack.hsl.is_neutral():
            out = _apply_hsl(out, stack.hsl)
        if stack.curves.enabled and not stack.curves.is_neutral():
            out = _apply_curves(out, stack.curves)
        if stack.wheels.enabled and not stack.wheels.is_neutral():
            out = _apply_wheels(out, stack.wheels)

        # Bước 8: 3D LUT & Preset màu (cường độ 0% trả về nguyên ảnh trước Preset!)
        if stack.lut.enabled and stack.lut.lut_path and stack.lut.intensity > 0.1:
            lut = self._get_lut(stack.lut.lut_path)
            if lut is not None:
                out = lut.apply(out, stack.lut.intensity / 100.0)

        p_int = _interp_kf(stack.keyframes.get("preset_intensity", []), time_ms, stack.preset_intensity)
        if stack.preset_id and p_int > 0.1:
            preset = self.preset_lib.get(stack.preset_id)
            if preset is not None:
                pb, pw = preset.to_basic_and_wheels()
                p_img = _apply_basic_adjustments(out, pb, time_ms)
                p_img = _apply_wheels(p_img, pw)
                a = max(0.0, min(1.0, p_int / 100.0))
                out = out * (1.0 - a) + p_img * a

        # Bước 9: Làm đẹp khuôn mặt
        if stack.beauty.enabled:
            out = _apply_beauty(out, stack.beauty)

        # Bước 10: Chuỗi hiệu ứng chuyển động (Effect Stack)
        for fx in stack.effects:
            if fx.enabled:
                out = _apply_motion_fx(out, fx, time_ms)

        # Bộ lọc theo vùng (Regional Mask)
        if stack.mask.enabled:
            m = _build_filter_mask(out.shape[0], out.shape[1], stack.mask)
            out = orig * (1.0 - m) + out * m

        return np.clip(out, 0.0, 1.0)

    def apply_to_qimage(self, frame: QImage, stack: ColorGradeStack, time_ms: int = 0, use_proxy: bool = False) -> QImage:
        if frame.isNull() or not stack.enabled or not stack.has_any_active_change():
            return frame
        work = frame
        if use_proxy:
            proxy_h = {"360p": 360, "540p": 540, "720p": 720, "1080p": 1080}.get(stack.proxy_res, 720)
            if frame.height() > proxy_h:
                work = frame.scaledToHeight(proxy_h)
        rgb = _qimage_to_rgb(work).astype(np.float32) / 255.0
        graded = self.apply_to_rgb_float(rgb, stack, time_ms)
        return _rgb_to_qimage(np.clip(graded * 255.0, 0, 255).astype(np.uint8))

    def render_preset_thumbnail(self, sample_frame: QImage, preset: ColorPreset, w: int = 108, h: int = 64) -> QImage:
        if sample_frame.isNull():
            base = QImage(w, h, QImage.Format.Format_RGB888)
            base.fill(QColor("#2b3648"))
        else:
            base = sample_frame.scaled(w, h)
        tmp_stack = ColorGradeStack(enabled=True, preset_id=preset.preset_id, preset_intensity=100.0)
        return self.apply_to_qimage(base, tmp_stack, time_ms=0, use_proxy=False)


def export_video_with_full_pipeline(
    video_path: Path,
    output_mp4: Path,
    color_stack: ColorGradeStack | None = None,
    sub_masks: list[SubMaskRegion] | None = None,
    text_layers: list[TextLayer] | None = None,
    options: TextExportOptions | None = None,
    audio_engine: AudioEngine | None = None,
    color_engine: ColorGradeEngine | None = None,
    mask_engine: SubMaskEngine | None = None,
    text_renderer: TextRenderer | None = None,
    preview_start_sec: float | None = None,
    preview_duration_sec: float | None = None,
    control: TaskControl | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    """Xuất video thật theo đúng thứ tự 14 bước chuẩn DaVinci / Premiere (KHÔNG dùng Proxy để xuất!):
    Video gốc -> Xoay/Tỷ lệ -> Che Sub/AI Inpaint -> AI Enhance + Chỉnh màu + HSL/Curves/Wheels + LUT/Preset + Beauty + FX -> Phụ đề Việt -> Text -> Watermark -> Mã hóa.
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video nguồn: {video_path}")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    eng = audio_engine or AudioEngine()
    opts = options or TextExportOptions()
    c_eng = color_engine or ColorGradeEngine()
    m_eng = mask_engine or SubMaskEngine(prefer_gpu=opts.prefer_gpu)
    t_ren = text_renderer or TextRenderer()

    ffmpeg_p = _resolve_ffmpeg_path(eng)
    src_w, src_h, dur_sec, _ = probe_video_info(eng, video_path)
    out_w, out_h = resolve_target_dimensions(src_w, src_h, opts.resolution, opts.aspect_ratio)
    fps = int(opts.fps) if opts.fps in {24, 25, 30, 50, 60} else 30

    start_s = max(0.0, float(preview_start_sec or 0.0))
    eff_dur = min(dur_sec - start_s, float(preview_duration_sec)) if preview_duration_sec else max(0.2, dur_sec - start_s)
    eff_dur = max(0.2, eff_dur)
    total_frames = max(1, int(round(eff_dur * fps)))

    if on_progress:
        on_progress(5, f"Chuẩn bị xuất {out_w}×{out_h} @ {fps}fps ({total_frames} khung)...")

    v_filters = [
        f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease",
        f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:black",
        f"fps={fps}",
    ]
    if opts.flip_h:
        v_filters.append("hflip")
    if opts.flip_v:
        v_filters.append("vflip")

    dec_cmd = [str(ffmpeg_p), "-hide_banner", "-loglevel", "error"]
    if start_s > 0:
        dec_cmd.extend(["-ss", f"{start_s:.3f}"])
    dec_cmd.extend(["-i", str(video_path)])
    if preview_duration_sec:
        dec_cmd.extend(["-t", f"{eff_dur:.3f}"])
    dec_cmd.extend(["-vf", ",".join(v_filters), "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"])

    codec = "h264_nvenc" if (opts.prefer_gpu and _has_nvenc(ffmpeg_p)) else "libx264"
    enc_cmd = [
        str(ffmpeg_p), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{out_w}x{out_h}", "-r", str(fps), "-i", "pipe:0",
    ]
    if start_s > 0:
        enc_cmd.extend(["-ss", f"{start_s:.3f}"])
    enc_cmd.extend(["-i", str(video_path)])
    if preview_duration_sec:
        enc_cmd.extend(["-t", f"{eff_dur:.3f}"])
    enc_cmd.extend(["-map", "0:v:0", "-map", "1:a?", "-c:a", "aac", "-b:a", "192k"])
    if codec == "h264_nvenc":
        enc_cmd.extend(["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20", "-pix_fmt", "yuv420p"])
    else:
        enc_cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p"])
    enc_cmd.extend(["-movflags", "+faststart", "-shortest", str(output_mp4)])

    dec = subprocess.Popen(dec_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **no_window_kwargs())
    enc = subprocess.Popen(enc_cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **no_window_kwargs())
    assert dec.stdout is not None and enc.stdin is not None and enc.stderr is not None

    err_chunks: list[bytes] = []
    t_err = threading.Thread(target=lambda: err_chunks.append(enc.stderr.read()), daemon=True)
    t_err.start()

    frame_bytes_len = out_w * out_h * 3
    f_idx = 0
    try:
        while True:
            if control:
                control.check_point()
            raw = dec.stdout.read(frame_bytes_len)
            if len(raw) < frame_bytes_len:
                break
            t_ms = int(round((start_s + (f_idx / fps)) * 1000.0))
            qimg = QImage(raw, out_w, out_h, out_w * 3, QImage.Format.Format_RGB888).copy()

            # Bước 3: Che Sub / AI Inpaint
            if sub_masks:
                qimg = m_eng.apply_masks_to_qimage(qimg, sub_masks, t_ms)

            # Bước 4–10: Bộ lọc màu, HSL, Curves, Wheels, LUT, Preset, Beauty, Hiệu ứng (KHÔNG dùng Proxy!)
            if color_stack and color_stack.enabled and color_stack.has_any_active_change():
                qimg = c_eng.apply_to_qimage(qimg, color_stack, t_ms, use_proxy=False)

            # Bước 11–13: Phụ đề Việt, Text & Watermark vẽ sau cùng (KHÔNG bị đổi màu bởi Bộ lọc!)
            if text_layers:
                active_txt = [ly for ly in text_layers if ly.visible and ly.start_ms <= t_ms <= ly.end_ms]
                if active_txt:
                    p = QPainter(qimg)
                    try:
                        t_ren.render_layers(p, active_txt, t_ms, out_w, out_h)
                    finally:
                        p.end()

            try:
                enc.stdin.write(_qimage_to_rgb(qimg).tobytes())
            except BrokenPipeError:
                break

            f_idx += 1
            if on_progress and (f_idx % max(1, fps // 2) == 0 or f_idx == total_frames):
                on_progress(min(96, 10 + int(min(1.0, f_idx / total_frames) * 86)), f"Đang xuất khung {f_idx}/{total_frames}...")
    finally:
        try:
            dec.stdout.close()
            dec.wait(timeout=5)
        except Exception:
            dec.kill()
        try:
            enc.stdin.close()
        except Exception:
            pass

    t_err.join(timeout=5)
    ret = enc.wait()
    if ret != 0 or not output_mp4.exists() or output_mp4.stat().st_size == 0:
        err_msg = b"".join(err_chunks).decode("utf-8", errors="ignore")[-400:]
        raise RuntimeError(f"Xuất video Bộ lọc thất bại (mã {ret}): {err_msg}")

    if on_progress:
        on_progress(100, f"Hoàn tất xuất video: {output_mp4.name}")
    return output_mp4
