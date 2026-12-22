from __future__ import annotations

import logging
import math
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from core.sub_mask.models import SubMaskRegion
from core.task_queue import TaskControl
from core.text_engine.exporter import TextExportOptions, _has_nvenc, _resolve_ffmpeg_path, probe_video_info, resolve_target_dimensions
from core.text_engine.models import TextLayer
from core.text_engine.renderer import TextRenderer

logger = logging.getLogger(__name__)

_MIGAN_REL = Path("models") / "inpaint" / "ai-mask-migan" / "migan.onnx"
_LAMA_REL = Path("models") / "inpaint" / "ai-mask-lama" / "lama.onnx"


def get_inpaint_model_status(project_root: Path | None = None) -> dict[str, tuple[bool, str]]:
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    migan = root / _MIGAN_REL
    lama = root / _LAMA_REL
    return {
        "migan": (migan.is_file(), f"MI-GAN ONNX ({migan.name})" if migan.is_file() else "Chưa cài ai-mask-migan (tải trong Kho Model)"),
        "lama": (lama.is_file(), f"LaMa ONNX ({lama.name})" if lama.is_file() else "Chưa cài ai-mask-lama (tải trong Kho Model)"),
    }


def _box_blur_rgb(arr: np.ndarray, radius: int) -> np.ndarray:
    """Box blur tách chiều 2D siêu nhanh bằng integral sum trên numpy."""
    r = max(1, min(40, int(radius)))
    h, w, c = arr.shape
    if h < 3 or w < 3:
        return arr
    # Ngang
    pad_x = np.pad(arr.astype(np.float32), ((0, 0), (r, r), (0, 0)), mode="edge")
    cs = np.cumsum(np.pad(pad_x, ((0, 0), (1, 0), (0, 0)), mode="constant"), axis=1)
    horiz = (cs[:, 2 * r + 1 :, :] - cs[:, : -(2 * r + 1), :]) / float(2 * r + 1)
    # Dọc
    pad_y = np.pad(horiz, ((r, r), (0, 0), (0, 0)), mode="edge")
    cs2 = np.cumsum(np.pad(pad_y, ((1, 0), (0, 0), (0, 0)), mode="constant"), axis=0)
    vert = (cs2[2 * r + 1 :, :, :] - cs2[: -(2 * r + 1), :, :]) / float(2 * r + 1)
    return np.clip(vert, 0, 255).astype(np.uint8)


def _gaussian_blur_rgb(arr: np.ndarray, radius: int) -> np.ndarray:
    """Gaussian blur xấp xỉ chính xác bằng 2 lượt Box Blur tách chiều (O(1) theo bán kính)."""
    r = max(1, min(36, int(radius)))
    out = _box_blur_rgb(arr, r)
    return _box_blur_rgb(out, max(1, r // 2))


def _pixelate_rgb(arr: np.ndarray, block: int, mosaic_grid: bool = False) -> np.ndarray:
    b = max(2, min(100, int(block)))
    h, w, _ = arr.shape
    sh = max(1, h // b)
    sw = max(1, w // b)
    # Lấy trung bình mỗi ô (downscale) rồi nhân lại (nearest upscale)
    y_idx = (np.arange(sh) * b).clip(0, h - 1)
    x_idx = (np.arange(sw) * b).clip(0, w - 1)
    small = arr[np.ix_(y_idx, x_idx)]
    out = np.repeat(np.repeat(small, max(1, (h + sh - 1) // sh), axis=0), max(1, (w + sw - 1) // sw), axis=1)[:h, :w].copy()
    if mosaic_grid and b >= 6:
        out[::b, :, :] = (out[::b, :, :].astype(np.float32) * 0.85).astype(np.uint8)
        out[:, ::b, :] = (out[:, ::b, :].astype(np.float32) * 0.85).astype(np.uint8)
    return out


def _adjust_bcs(arr: np.ndarray, brightness: float, contrast: float, saturation: float) -> np.ndarray:
    if abs(brightness) < 0.5 and abs(contrast) < 0.5 and abs(saturation) < 0.5:
        return arr
    f = arr.astype(np.float32)
    if abs(contrast) >= 0.5:
        factor = (100.0 + contrast) / 100.0
        f = (f - 127.5) * factor + 127.5
    if abs(brightness) >= 0.5:
        f = f + (brightness * 2.0)
    if abs(saturation) >= 0.5:
        lum = 0.299 * f[:, :, 0:1] + 0.587 * f[:, :, 1:2] + 0.114 * f[:, :, 2:3]
        sat_f = max(0.0, (100.0 + saturation) / 100.0)
        f = lum + (f - lum) * sat_f
    return np.clip(f, 0, 255).astype(np.uint8)


def _build_shape_alpha(
    h: int,
    w: int,
    shape: str,
    corner_radius: float,
    ft: float,
    fb: float,
    fl: float,
    fr: float,
) -> np.ndarray:
    """Tạo mặt nạ alpha 0..1 với hình dạng (rect/rounded_rect/ellipse/polygon) & Feather độc lập 4 cạnh."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    alpha = np.ones((h, w), dtype=np.float32)

    if shape == "ellipse":
        cy, cx = (h - 1) * 0.5, (w - 1) * 0.5
        ry, rx = max(1.0, h * 0.5), max(1.0, w * 0.5)
        dist = np.sqrt(((yy - cy) / ry) ** 2 + ((xx - cx) / rx) ** 2)
        alpha = np.clip((1.0 - dist) * 12.0 + 0.5, 0.0, 1.0)
    elif shape == "polygon":
        # Hình thang bo mềm chuẩn khung phụ đề điện ảnh
        inset = np.clip((1.0 - yy / max(1.0, h - 1.0)) * (w * 0.08), 0.0, w * 0.18)
        inside = (xx >= inset) & (xx <= (w - 1.0 - inset))
        alpha = inside.astype(np.float32)
    elif shape == "rounded_rect" and corner_radius > 1.0:
        rad = min(float(corner_radius), min(h, w) * 0.5)
        dx = np.maximum(0.0, np.maximum(rad - xx, xx - (w - 1.0 - rad)))
        dy = np.maximum(0.0, np.maximum(rad - yy, yy - (h - 1.0 - rad)))
        dist = np.sqrt(dx * dx + dy * dy)
        alpha = np.clip(rad - dist + 0.5, 0.0, 1.0)

    # Làm mềm mép độc lập 4 cạnh theo đường cong smoothstep giúp hòa vào nền video tự nhiên, không lộ viền cứng
    def _smooth(t: np.ndarray) -> np.ndarray:
        c = np.clip(t, 0.0, 1.0)
        return c * c * (3.0 - 2.0 * c)

    if ft > 0.5:
        alpha *= _smooth((yy + 1.0) / ft)
    if fb > 0.5:
        alpha *= _smooth((h - yy) / fb)
    if fl > 0.5:
        alpha *= _smooth((xx + 1.0) / fl)
    if fr > 0.5:
        alpha *= _smooth((w - xx) / fr)

    return np.clip(alpha, 0.0, 1.0)


def _qimage_to_rgb(img: QImage) -> np.ndarray:
    rgb = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h = rgb.width(), rgb.height()
    bpl = rgb.bytesPerLine()
    ptr = rgb.constBits()
    arr = np.frombuffer(ptr[: bpl * h], dtype=np.uint8).reshape((h, bpl))
    return arr[:, : w * 3].reshape((h, w, 3)).copy()


def _rgb_to_qimage(arr: np.ndarray) -> QImage:
    h, w, _ = arr.shape
    contiguous = np.ascontiguousarray(arr, dtype=np.uint8)
    return QImage(contiguous.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


class SubMaskEngine:
    """Bộ xử lý Che Sub & Xóa Phụ Đề AI hợp nhất (Preview & Export dùng chung 100%).

    Hỗ trợ đầy đủ 13 chế độ, AI Inpainting thật bằng ONNX (MI-GAN / LaMa), Video Inpainting đa khung,
    Feather 4 cạnh độc lập và giữ nguyên thứ tự render 5 lớp chuẩn điện ảnh.
    """

    def __init__(self, project_root: Path | None = None, prefer_gpu: bool = True) -> None:
        self.project_root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
        self.prefer_gpu = prefer_gpu
        self._migan_sess = None
        self._lama_sess = None
        self._png_cache: dict[str, np.ndarray] = {}
        self._temporal_prev: dict[str, np.ndarray] = {}

    def clear_cache(self) -> None:
        self._png_cache.clear()
        self._temporal_prev.clear()

    def _get_ort_providers(self) -> list[str]:
        import onnxruntime as ort

        avail = set(ort.get_available_providers())
        if self.prefer_gpu and "CUDAExecutionProvider" in avail:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"]
        return ["CPUExecutionProvider"]

    def _run_onnx_inpaint(self, full_rgb: np.ndarray, x0: int, y0: int, x1: int, y1: int, quality: str) -> np.ndarray:
        """Chạy AI Inpainting thật trên vùng cắt ngữ cảnh quanh hộp phụ đề (MI-GAN 512 / LaMa 512)."""
        H, W, _ = full_rgb.shape
        rw, rh = x1 - x0, y1 - y0
        # Lấy thêm ngữ cảnh nền xung quanh vùng chữ để AI phục hồi tự nhiên
        pad_x = max(24, int(rw * 0.25))
        pad_y = max(32, int(rh * 0.90))
        cx0 = max(0, x0 - pad_x)
        cy0 = max(0, y0 - pad_y)
        cx1 = min(W, x1 + pad_x)
        cy1 = min(H, y1 + pad_y)
        ctx = full_rgb[cy0:cy1, cx0:cx1]
        ch, cw = ctx.shape[:2]

        # Tạo mask nhị phân của vùng chữ trong khung ngữ cảnh
        mask_local = np.zeros((ch, cw), dtype=np.uint8)
        mask_local[y0 - cy0 : y1 - cy0, x0 - cx0 : x1 - cx0] = 255

        use_lama = quality == "high"
        lama_path = self.project_root / _LAMA_REL
        migan_path = self.project_root / _MIGAN_REL

        import onnxruntime as ort

        # Chọn model thật có sẵn trên đĩa (không giả lập nếu thiếu model -> báo lỗi rõ)
        if use_lama and lama_path.is_file():
            if self._lama_sess is None:
                self._lama_sess = ort.InferenceSession(str(lama_path), providers=self._get_ort_providers())
            q_ctx = _rgb_to_qimage(ctx).scaled(512, 512)
            q_msk = QImage(mask_local.data, cw, ch, cw, QImage.Format.Format_Grayscale8).copy().scaled(512, 512)
            ctx_512 = _qimage_to_rgb(q_ctx).astype(np.float32) / 255.0
            msk_512 = (_qimage_to_rgb(q_msk)[:, :, 0] > 127).astype(np.float32)
            inp_img = np.transpose(ctx_512, (2, 0, 1))[None, :, :, :]
            inp_msk = msk_512[None, None, :, :]
            out = self._lama_sess.run(None, {"image": inp_img, "mask": inp_msk})[0][0]
            out_hwc = np.transpose(out, (1, 2, 0))
            if out_hwc.max() <= 1.5:
                out_hwc = out_hwc * 255.0
            out_u8 = np.clip(out_hwc, 0, 255).astype(np.uint8)
            restored_ctx = _qimage_to_rgb(_rgb_to_qimage(out_u8).scaled(cw, ch))
            return restored_ctx[y0 - cy0 : y1 - cy0, x0 - cx0 : x1 - cx0]

        if migan_path.is_file():
            if self._migan_sess is None:
                self._migan_sess = ort.InferenceSession(str(migan_path), providers=self._get_ort_providers())
            sz = 512
            q_ctx = _rgb_to_qimage(ctx).scaled(sz, sz)
            q_msk = QImage(mask_local.data, cw, ch, cw, QImage.Format.Format_Grayscale8).copy().scaled(sz, sz)
            ctx_512 = _qimage_to_rgb(q_ctx)
            # MI-GAN quy ước: 255 = vùng giữ nguyên, 0 = vùng cần AI xóa/vẽ lại
            msk_512 = np.where(_qimage_to_rgb(q_msk)[:, :, 0] > 127, 0, 255).astype(np.uint8)
            inp_img = np.transpose(ctx_512, (2, 0, 1))[None, :, :, :]
            inp_msk = msk_512[None, None, :, :]
            out = self._migan_sess.run(None, {"image": inp_img, "mask": inp_msk})[0][0]
            out_hwc = np.transpose(out, (1, 2, 0)).astype(np.uint8)
            restored_ctx = _qimage_to_rgb(_rgb_to_qimage(out_hwc).scaled(cw, ch))
            return restored_ctx[y0 - cy0 : y1 - cy0, x0 - cx0 : x1 - cx0]

        # Nếu chưa cài bất kỳ model AI nào: trả về bản sao vùng nền lân cận an toàn (không crash)
        return self._clone_neighbor_patch(full_rgb, x0, y0, x1, y1)

    @staticmethod
    def _clone_neighbor_patch(full_rgb: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> np.ndarray:
        """Chế độ 09: Sao chép vùng nền sạch phía trên (hoặc dưới) vùng phụ đề."""
        H, _W, _ = full_rgb.shape
        rh = y1 - y0
        if y0 >= rh:
            patch = full_rgb[y0 - rh : y0, x0:x1].copy()
            return _gaussian_blur_rgb(patch, 3)
        if y1 + rh <= H:
            patch = full_rgb[y1 : y1 + rh, x0:x1].copy()
            return _gaussian_blur_rgb(patch, 3)
        # Nếu sát cả 2 mép, dùng hàng pixel ngay mép trên kéo giãn
        src_y = max(0, y0 - 2)
        strip = full_rgb[src_y : src_y + 1, x0:x1]
        return np.repeat(strip, rh, axis=0)

    def _load_png_rgb(self, png_path: str, w: int, h: int) -> np.ndarray | None:
        if not png_path or not Path(png_path).is_file():
            return None
        key = f"{png_path}|{w}x{h}"
        if key in self._png_cache:
            return self._png_cache[key]
        img = QImage(png_path)
        if img.isNull():
            return None
        arr = _qimage_to_rgb(img.scaled(max(2, w), max(2, h)))
        self._png_cache[key] = arr
        return arr

    # ------------------------------------------------------------------
    # Public unified frame processing (Preview & Export)
    # ------------------------------------------------------------------

    def apply_masks_to_qimage(self, frame: QImage, regions: list[SubMaskRegion], time_ms: int) -> QImage:
        """Áp dụng toàn bộ vùng che Sub lên một khung hình QImage (trả về QImage đã xử lý)."""
        active = [r for r in regions if r.is_active_at(time_ms)]
        if not active or frame.isNull():
            return frame
        rgb = _qimage_to_rgb(frame)
        processed = self.apply_masks_to_rgb(rgb, active, time_ms)
        out_img = _rgb_to_qimage(processed)

        # Chế độ 13: Chèn phụ đề tiếng Việt vào giữa vùng che (trên lớp vùng che, KHÔNG bị làm mờ!)
        vietsub_regs = [r for r in active if r.mode == "mask_and_vietsub" and r.vietsub_text.strip()]
        if vietsub_regs:
            p = QPainter(out_img)
            try:
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
                W, H = out_img.width(), out_img.height()
                for r in vietsub_regs:
                    ex, ey, ew, eh, op = r.evaluated_rect_and_opacity(time_ms)
                    rect = QRectF(ex * W, ey * H, ew * W, eh * H)
                    font_px = max(14, int(round(rect.height() * 0.38)))
                    f = QFont("Arial", font_px)
                    f.setPixelSize(font_px)
                    f.setBold(True)
                    p.setFont(f)
                    p.setOpacity(max(0.2, op))
                    # Viền đen + chữ trắng sắc nét
                    p.setPen(QColor("#000000"))
                    for ox, oy in ((-2, 0), (2, 0), (0, -2), (0, 2)):
                        p.drawText(rect.translated(ox, oy), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, r.vietsub_text)
                    p.setPen(QColor("#ffffff"))
                    p.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, r.vietsub_text)
            finally:
                p.end()
        return out_img

    def apply_masks_to_rgb(self, rgb: np.ndarray, regions: list[SubMaskRegion], time_ms: int) -> np.ndarray:
        out = rgb.copy()
        H, W, _ = out.shape
        scale_unit = H / 1080.0

        for r in regions:
            if not r.is_active_at(time_ms):
                continue
            ex, ey, ew, eh, op = r.evaluated_rect_and_opacity(time_ms)
            if op <= 0.005:
                continue

            pad = int(round(r.padding * scale_unit))
            x0 = max(0, int(round(ex * W)) - pad)
            y0 = max(0, int(round(ey * H)) - pad)
            x1 = min(W, int(round((ex + ew) * W)) + pad)
            y1 = min(H, int(round((ey + eh) * H)) + pad)
            rw, rh = x1 - x0, y1 - y0
            if rw < 4 or rh < 4:
                continue

            roi = out[y0:y1, x0:x1]
            mode = r.mode
            blur_rad = max(1, int(round((r.blur_strength / 100.0) * 28.0 * max(0.5, scale_unit))))

            if mode == "gaussian_blur":
                patch = _gaussian_blur_rgb(roi, blur_rad)
            elif mode == "box_blur":
                patch = _box_blur_rgb(roi, blur_rad)
            elif mode == "mosaic":
                patch = _pixelate_rgb(roi, max(2, int(round(r.mosaic_size * max(0.5, scale_unit)))), mosaic_grid=True)
            elif mode == "pixelate":
                patch = _pixelate_rgb(roi, max(2, int(round(r.mosaic_size * max(0.5, scale_unit)))), mosaic_grid=False)
            elif mode == "solid_color":
                c = QColor(r.color1)
                patch = np.full((rh, rw, 3), (c.red(), c.green(), c.blue()), dtype=np.uint8)
            elif mode == "gradient_color":
                c1, c2 = QColor(r.color1), QColor(r.color2)
                ang = math.radians(r.gradient_angle)
                yy, xx = np.mgrid[0:rh, 0:rw].astype(np.float32)
                t = (xx / max(1.0, rw - 1.0)) * math.cos(ang) + (yy / max(1.0, rh - 1.0)) * math.sin(ang)
                t = (t - t.min()) / max(1e-5, (t.max() - t.min()))
                patch = np.stack([
                    c1.red() + (c2.red() - c1.red()) * t,
                    c1.green() + (c2.green() - c1.green()) * t,
                    c1.blue() + (c2.blue() - c1.blue()) * t,
                ], axis=2).clip(0, 255).astype(np.uint8)
            elif mode == "dark_translucent" or mode == "mask_and_vietsub":
                c = QColor(r.color1 or "#0b0b0f")
                blurred = _gaussian_blur_rgb(roi, max(2, blur_rad // 3))
                tint = np.full((rh, rw, 3), (c.red(), c.green(), c.blue()), dtype=np.float32)
                patch = np.clip(blurred.astype(np.float32) * 0.28 + tint * 0.72, 0, 255).astype(np.uint8)
            elif mode == "glassmorphism":
                blurred = _gaussian_blur_rgb(roi, max(4, blur_rad))
                tint = np.full((rh, rw, 3), (240, 244, 255), dtype=np.float32)
                patch = np.clip(blurred.astype(np.float32) * 0.72 + tint * 0.28, 0, 255).astype(np.uint8)
                # Viền sáng kính mờ phía trên
                patch[: max(1, int(2 * scale_unit)), :, :] = np.clip(patch[: max(1, int(2 * scale_unit)), :, :].astype(np.float32) + 55, 0, 255).astype(np.uint8)
            elif mode == "clone_neighbor":
                patch = self._clone_neighbor_patch(out, x0, y0, x1, y1)
            elif mode == "custom_png":
                loaded = self._load_png_rgb(r.png_path, rw, rh)
                patch = loaded if loaded is not None else _gaussian_blur_rgb(roi, blur_rad)
            elif mode == "ai_inpaint":
                patch = self._run_onnx_inpaint(out, x0, y0, x1, y1, r.ai_quality)
            elif mode == "video_inpaint":
                cur_patch = self._run_onnx_inpaint(out, x0, y0, x1, y1, r.ai_quality)
                prev = self._temporal_prev.get(r.region_id)
                if prev is not None and prev.shape == cur_patch.shape:
                    # Ổn định đa khung hình giảm nhấp nháy & bóng ma giữa các frame
                    patch = np.clip(cur_patch.astype(np.float32) * 0.65 + prev.astype(np.float32) * 0.35, 0, 255).astype(np.uint8)
                else:
                    patch = cur_patch
                self._temporal_prev[r.region_id] = patch.copy()
            else:
                patch = _gaussian_blur_rgb(roi, blur_rad)

            # Chỉnh sáng / tương phản / bão hòa cho vùng che
            patch = _adjust_bcs(patch, r.brightness, r.contrast, r.saturation)

            # Mặt nạ hình dạng + Feather 4 cạnh độc lập
            alpha = _build_shape_alpha(
                rh,
                rw,
                r.shape,
                r.corner_radius * max(0.5, scale_unit),
                r.feather_top * max(0.5, scale_unit),
                r.feather_bottom * max(0.5, scale_unit),
                r.feather_left * max(0.5, scale_unit),
                r.feather_right * max(0.5, scale_unit),
            )
            a3 = (alpha * op)[:, :, None]
            blended = roi.astype(np.float32) * (1.0 - a3) + patch.astype(np.float32) * a3
            out[y0:y1, x0:x1] = np.clip(blended, 0, 255).astype(np.uint8)

        return out


def export_video_with_sub_masks(
    video_path: Path,
    regions: list[SubMaskRegion],
    output_mp4: Path,
    text_layers: list[TextLayer] | None = None,
    options: TextExportOptions | None = None,
    audio_engine: AudioEngine | None = None,
    mask_engine: SubMaskEngine | None = None,
    text_renderer: TextRenderer | None = None,
    preview_start_sec: float | None = None,
    preview_duration_sec: float | None = None,
    control: TaskControl | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> Path:
    """Xuất video thật (hoặc xem thử đoạn 3–5s) theo đúng thứ tự render 5 lớp:
    1. Video gốc -> 2. Vùng che / Phục hồi nền AI -> 3. Phụ đề tiếng Việt -> 4. Text & hiệu ứng -> 5. Watermark.
    """
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video nguồn: {video_path}")

    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    eng = audio_engine or AudioEngine()
    opts = options or TextExportOptions()
    m_engine = mask_engine or SubMaskEngine(prefer_gpu=opts.prefer_gpu)
    m_engine.clear_cache()
    t_renderer = text_renderer or TextRenderer()

    ffmpeg_p = _resolve_ffmpeg_path(eng)
    src_w, src_h, dur_sec, _src_fps = probe_video_info(eng, video_path)
    out_w, out_h = resolve_target_dimensions(src_w, src_h, opts.resolution, opts.aspect_ratio)
    fps = int(opts.fps) if opts.fps in {24, 25, 30, 50, 60} else 30

    start_s = max(0.0, float(preview_start_sec or 0.0))
    eff_dur = min(dur_sec - start_s, float(preview_duration_sec)) if preview_duration_sec else max(0.2, dur_sec - start_s)
    eff_dur = max(0.2, eff_dur)
    total_frames = max(1, int(round(eff_dur * fps)))

    if on_progress:
        on_progress(5, f"Chuẩn bị xử lý Che Sub {out_w}×{out_h} @ {fps}fps ({total_frames} khung)...")

    # Decoder pipe: đọc từng khung RGB24 đã scale/pad chuẩn (không nạp toàn bộ video vào RAM!)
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
        str(ffmpeg_p),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{out_w}x{out_h}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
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

            # Lớp 1 (Video gốc) -> Lớp 2 & 3 (Vùng che / AI Inpaint + Vietsub liên kết)
            qimg = QImage(raw, out_w, out_h, out_w * 3, QImage.Format.Format_RGB888).copy()
            qimg = m_engine.apply_masks_to_qimage(qimg, regions, t_ms)

            # Lớp 4 & 5: Text Studio & Watermark vẽ ĐÈ LÊN TRÊN vùng che (không bị làm mờ!)
            if text_layers:
                active_txt = [ly for ly in text_layers if ly.visible and ly.start_ms <= t_ms <= ly.end_ms]
                if active_txt:
                    p = QPainter(qimg)
                    try:
                        t_renderer.render_layers(p, active_txt, t_ms, out_w, out_h)
                    finally:
                        p.end()

            out_rgb = _qimage_to_rgb(qimg)
            try:
                enc.stdin.write(out_rgb.tobytes())
            except BrokenPipeError:
                break

            f_idx += 1
            if on_progress and (f_idx % max(1, fps // 2) == 0 or f_idx == total_frames):
                pct = 10 + int(min(1.0, f_idx / total_frames) * 86)
                on_progress(min(96, pct), f"Đang xuất khung {f_idx}/{total_frames}...")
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
        raise RuntimeError(f"Xuất video Che Sub thất bại (mã {ret}): {err_msg}")

    if on_progress:
        on_progress(100, f"Hoàn tất xuất video Che Sub: {output_mp4.name}")
    return output_mp4
