from __future__ import annotations

import hashlib
import json
import logging
import os
import site
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtGui import QImage

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from core.sub_mask.models import SubMaskRegion

logger = logging.getLogger(__name__)
_CUDA_DLL_REGISTERED = False


def register_cuda_dll_dirs() -> None:
    """Đăng ký thư mục DLL CUDA/cuDNN từ pip nvidia-* để ONNX Runtime CUDAExecutionProvider chạy trên Windows."""
    global _CUDA_DLL_REGISTERED
    if _CUDA_DLL_REGISTERED or os.name != "nt":
        return
    _CUDA_DLL_REGISTERED = True
    try:
        for sp in site.getsitepackages():
            nv = Path(sp) / "nvidia"
            if not nv.is_dir():
                continue
            for bin_dir in nv.glob("*/bin"):
                if bin_dir.is_dir():
                    try:
                        os.add_dll_directory(str(bin_dir))
                    except OSError:
                        pass
                    if str(bin_dir) not in os.environ.get("PATH", ""):
                        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    except Exception:
        pass

SCAN_MODES: list[tuple[str, str, float]] = [
    # (code, label_vi, sample_fps)
    ("fast", "Quét nhanh (0.5 khung/giây)", 0.5),
    ("standard", "Quét tiêu chuẩn (1 khung/giây)", 1.0),
    ("accurate", "Quét chính xác cao (2 khung/giây)", 2.0),
]

_DET_MODEL_REL = Path("models") / "ocr" / "rapidocr-zh" / "ch_PP-OCRv4_det_infer.onnx"


def find_ocr_det_model(project_root: Path | None = None) -> Path | None:
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    candidate = root / _DET_MODEL_REL
    return candidate if candidate.is_file() else None


def get_ocr_model_status(project_root: Path | None = None) -> tuple[bool, str]:
    p = find_ocr_det_model(project_root)
    if p is not None:
        return True, f"Sẵn sàng: PP-OCRv4 DBNet ({p.name})"
    return False, f"Chưa cài model OCR ({_DET_MODEL_REL}). Vào Kho Model để tải rapidocr-zh."


@dataclass
class SubtitleDetectResult:
    regions: list[SubMaskRegion] = field(default_factory=list)
    frames_scanned: int = 0
    frames_with_sub: int = 0
    from_cache: bool = False
    message: str = ""


def _qimage_to_rgb_numpy(img: QImage) -> np.ndarray:
    rgb = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h = rgb.width(), rgb.height()
    bpl = rgb.bytesPerLine()
    ptr = rgb.constBits()
    arr = np.frombuffer(ptr[: bpl * h], dtype=np.uint8).reshape((h, bpl))
    return arr[:, : w * 3].reshape((h, w, 3)).copy()


def _detect_text_box_on_frame(
    session,
    input_name: str,
    rgb: np.ndarray,
    roi_y_min: float = 0.56,
    roi_y_max: float = 0.99,
    prob_thresh: float = 0.25,
) -> tuple[float, float, float, float] | None:
    """Chạy RapidOCR PP-OCRv4 DBNet (chuẩn hóa BGR ImageNet) để đo biên chữ phụ đề cứng chuẩn xác, phủ kín cả viền/bóng."""
    h_orig, w_orig = rgb.shape[:2]
    ry0 = max(0, int(round(h_orig * roi_y_min)))
    ry1 = min(h_orig, int(round(h_orig * roi_y_max)))
    if ry1 - ry0 < 16 or w_orig < 32:
        return None
    crop = rgb[ry0:ry1, :, :]
    ch, cw = crop.shape[:2]

    # Chuẩn hóa kích thước chia hết cho 32 (tối ưu cho cả video dọc 9:16 và ngang 16:9)
    target_w = min(640, max(160, int(round(cw / 32.0)) * 32))
    scale = target_w / max(1, cw)
    target_h = max(32, int(round((ch * scale) / 32.0)) * 32)

    qcrop = QImage(crop.data, cw, ch, cw * 3, QImage.Format.Format_RGB888).copy()
    qres = qcrop.scaled(target_w, target_h)
    resized_rgb = _qimage_to_rgb_numpy(qres).astype(np.float32)

    # Chuẩn hóa chuẩn PaddleOCR PP-OCRv4 DBNet: BGR / 255 -> (x - mean) / std
    bgr = resized_rgb[:, :, ::-1] / 255.0
    mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
    norm = (bgr - mean) / std
    inp = np.transpose(norm, (2, 0, 1))[None, :, :, :].astype(np.float32)

    out = session.run(None, {input_name: inp})[0]
    prob = out[0, 0]  # [target_h, target_w]
    mask = prob > prob_thresh
    if int(mask.sum()) < 16:
        return None

    # Chiếu theo hàng & cột để gom đúng dòng chữ phụ đề và loại bỏ nhiễu đơn lẻ
    row_counts = mask.sum(axis=1)
    col_counts = mask.sum(axis=0)
    ys = np.where(row_counts >= max(3, int(target_w * 0.018)))[0]
    xs = np.where(col_counts >= 2)[0]
    if len(ys) < 2 or len(xs) < 4:
        return None

    # Phủ rộng vừa đủ để che kín hoàn toàn viền đen/bóng đổ quanh phụ đề gốc mà không lấn nền thừa
    nx1 = max(0.0, float(xs[0]) / target_w - 0.028)
    nx2 = min(1.0, float(xs[-1]) / target_w + 0.028)
    ny1 = roi_y_min + (float(ys[0]) / target_h) * (roi_y_max - roi_y_min) - 0.016
    ny2 = roi_y_min + (float(ys[-1]) / target_h) * (roi_y_max - roi_y_min) + 0.024
    ny1 = max(0.0, min(0.96, ny1))
    ny2 = max(ny1 + 0.044, min(1.0, ny2))
    return (nx1, ny1, max(0.08, nx2 - nx1), max(0.044, ny2 - ny1))


def detect_subtitle_regions_in_video(
    video_path: Path,
    scan_mode: str = "standard",
    roi_y_min: float = 0.58,
    roi_y_max: float = 0.99,
    project_root: Path | None = None,
    cache_root: Path | None = None,
    audio_engine: AudioEngine | None = None,
    default_mode: str = "ai_inpaint",
    ai_quality: str = "migan",
    max_frames: int = 240,
    on_progress: Callable[[int, str], None] | None = None,
) -> SubtitleDetectResult:
    """Tự động dò vùng phụ đề cứng theo từng câu bằng RapidOCR PP-OCRv4 DBNet (CUDA/CPU) + cache."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return SubtitleDetectResult(message=f"Không tìm thấy video: {vpath}")

    det_model = find_ocr_det_model(project_root)
    if det_model is None:
        return SubtitleDetectResult(message="Chưa cài model OCR (rapidocr-zh). Hãy tải trong Kho Model trước.")

    fps_map = {code: fps for code, _lbl, fps in SCAN_MODES}
    sample_fps = fps_map.get(scan_mode, 1.0)

    # Kiểm tra cache OCR v3 (phủ biên rộng hơn để che sạch viền/bóng phụ đề)
    st = vpath.stat()
    ckey = hashlib.md5(
        f"v3_ppocr_cov|{vpath.resolve()}|{st.st_size}|{st.st_mtime_ns}|{scan_mode}|{roi_y_min:.2f}|{roi_y_max:.2f}".encode()
    ).hexdigest()[:16]
    cdir = Path(cache_root) if cache_root else (Path(__file__).resolve().parent.parent.parent / "data" / "cache" / "sub_ocr")
    cfile = cdir / f"{ckey}.json"
    if cfile.exists():
        try:
            cached = json.loads(cfile.read_text(encoding="utf-8"))
            regs = [SubMaskRegion.from_dict(r) for r in cached.get("regions", [])]
            for r in regs:
                r.mode = default_mode
                r.ai_quality = ai_quality
            return SubtitleDetectResult(
                regions=regs,
                frames_scanned=int(cached.get("frames_scanned", 0)),
                frames_with_sub=int(cached.get("frames_with_sub", 0)),
                from_cache=True,
                message=f"Đã nạp từ cache RapidOCR ({len(regs)} vùng · {cached.get('frames_with_sub', 0)}/{cached.get('frames_scanned', 0)} khung có sub).",
            )
        except Exception:
            pass

    if on_progress:
        on_progress(5, "Đang nạp model RapidOCR PP-OCRv4 DBNet...")

    register_cuda_dll_dirs()
    import onnxruntime as ort

    providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    avail = set(ort.get_available_providers())
    use_providers = [p for p in providers if p in avail] or ["CPUExecutionProvider"]
    session = ort.InferenceSession(str(det_model), providers=use_providers)
    input_name = session.get_inputs()[0].name

    # Trích khung hình mẫu ra thư mục tạm bằng FFmpeg
    eng = audio_engine or AudioEngine()
    ffmpeg = Path(eng._resolve_ffmpeg()) if hasattr(eng, "_resolve_ffmpeg") else Path(eng.ffmpeg_path)
    frames_dir = cdir / f"tmp_{ckey}"
    frames_dir.mkdir(parents=True, exist_ok=True)

    if on_progress:
        on_progress(15, f"Đang trích khung hình quét ({sample_fps} fps)...")

    cmd = [
        str(ffmpeg),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(vpath),
        "-vf",
        f"fps={sample_fps:.2f},scale='min(960,iw)':-2",
        "-frames:v",
        str(max(30, int(max_frames))),
        "-q:v",
        "4",
        str(frames_dir / "s_%04d.jpg"),
    ]
    subprocess.run(cmd, capture_output=True, check=False, timeout=120, **no_window_kwargs())
    frame_files = sorted(frames_dir.glob("s_*.jpg"))

    boxes: list[tuple[float, float, float, float]] = []
    intervals: list[list[int]] = []
    timed_boxes: list[list[float]] = []  # [s_ms, e_ms, x, y, w, h] bám biên từng câu
    step_ms = int(round(1000.0 / max(0.1, sample_fps)))

    for idx, fp in enumerate(frame_files):
        img = QImage(str(fp))
        if img.isNull():
            continue
        rgb = _qimage_to_rgb_numpy(img)
        box = _detect_text_box_on_frame(session, input_name, rgb, roi_y_min=roi_y_min, roi_y_max=roi_y_max)
        t_ms = idx * step_ms
        if box is not None:
            bx, by, bw, bh = box
            boxes.append(box)
            s_cur = max(0, t_ms - step_ms)
            e_cur = t_ms + step_ms
            if intervals and t_ms - intervals[-1][1] <= step_ms * 2:
                intervals[-1][1] = e_cur
            else:
                intervals.append([s_cur, e_cur])

            # Gom khung liền kề có biên chữ tương đồng thành 1 đoạn bám theo từng câu
            if (
                timed_boxes
                and s_cur <= timed_boxes[-1][1] + step_ms
                and abs(bx - timed_boxes[-1][2]) <= 0.045
                and abs(by - timed_boxes[-1][3]) <= 0.025
                and abs((bx + bw) - (timed_boxes[-1][2] + timed_boxes[-1][4])) <= 0.045
                and abs((by + bh) - (timed_boxes[-1][3] + timed_boxes[-1][5])) <= 0.025
            ):
                prev = timed_boxes[-1]
                nx1 = min(prev[2], bx)
                ny1 = min(prev[3], by)
                nx2 = max(prev[2] + prev[4], bx + bw)
                ny2 = max(prev[3] + prev[5], by + bh)
                prev[1] = float(e_cur)
                prev[2] = round(nx1, 4)
                prev[3] = round(ny1, 4)
                prev[4] = round(nx2 - nx1, 4)
                prev[5] = round(ny2 - ny1, 4)
            else:
                timed_boxes.append([float(s_cur), float(e_cur), round(bx, 4), round(by, 4), round(bw, 4), round(bh, 4)])

        if on_progress and (idx % 4 == 0 or idx == len(frame_files) - 1):
            pct = 20 + int((idx + 1) / max(1, len(frame_files)) * 75)
            on_progress(min(96, pct), f"Đang quét RapidOCR khung {idx + 1}/{len(frame_files)}...")

    # Dọn khung hình tạm
    for fp in frame_files:
        try:
            fp.unlink()
        except Exception:
            pass
    try:
        frames_dir.rmdir()
    except Exception:
        pass

    regions: list[SubMaskRegion] = []
    if boxes:
        xs1 = [b[0] for b in boxes]
        ys1 = [b[1] for b in boxes]
        xs2 = [b[0] + b[2] for b in boxes]
        ys2 = [b[1] + b[3] for b in boxes]
        gx1 = float(np.percentile(xs1, 8))
        gy1 = float(np.percentile(ys1, 8))
        gx2 = float(np.percentile(xs2, 92))
        gy2 = float(np.percentile(ys2, 92))
        med_h = float(np.median([b[3] for b in boxes]))
        max_allow_h = max(0.11, med_h * 2.3)
        for tb in timed_boxes:
            if tb[5] > max_allow_h:
                tb[3] = round(max(0.0, gy1), 4)
                tb[5] = round(min(1.0 - tb[3], max(0.036, gy2 - gy1)), 4)
        reg = SubMaskRegion(
            name="Tự động xóa Sub AI (RapidOCR)",
            x=round(max(0.0, gx1), 4),
            y=round(max(0.0, gy1), 4),
            w=round(min(1.0 - max(0.0, gx1), max(0.08, gx2 - gx1)), 4),
            h=round(min(1.0 - max(0.0, gy1), max(0.044, gy2 - gy1)), 4),
            mode=default_mode,
            ai_quality=ai_quality,
            blur_strength=70.0,
            padding=6.0,
            feather=8.0,
            feather_top=8.0,
            feather_bottom=8.0,
            feather_left=8.0,
            feather_right=8.0,
            only_when_detected=True,
            detected_intervals=intervals,
            detected_boxes=timed_boxes,
        )
        regions.append(reg)

    # Lưu cache OCR ra đĩa
    try:
        cdir.mkdir(parents=True, exist_ok=True)
        cfile.write_text(
            json.dumps(
                {
                    "regions": [r.to_dict() for r in regions],
                    "frames_scanned": len(frame_files),
                    "frames_with_sub": len(boxes),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception:
        pass

    if on_progress:
        on_progress(100, f"Hoàn tất RapidOCR: phát hiện phụ đề ở {len(boxes)}/{len(frame_files)} khung ({len(timed_boxes)} đoạn bám câu).")

    return SubtitleDetectResult(
        regions=regions,
        frames_scanned=len(frame_files),
        frames_with_sub=len(boxes),
        from_cache=False,
        message=(
            f"RapidOCR phát hiện phụ đề trên {len(boxes)}/{len(frame_files)} khung ({len(timed_boxes)} đoạn bám biên từng câu)."
            if regions
            else f"Không phát hiện phụ đề trong vùng quét ({len(frame_files)} khung)."
        ),
    )
