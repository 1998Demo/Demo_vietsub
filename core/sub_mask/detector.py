from __future__ import annotations

import hashlib
import json
import logging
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
    roi_y_min: float = 0.62,
    roi_y_max: float = 0.99,
    prob_thresh: float = 0.32,
) -> tuple[float, float, float, float] | None:
    """Chạy PP-OCRv4 DBNet trên vùng ROI để phát hiện hộp bao phụ đề chuẩn xác, bỏ qua biển hiệu/logo ngoài ROI."""
    h_orig, w_orig = rgb.shape[:2]
    ry0 = max(0, int(round(h_orig * roi_y_min)))
    ry1 = min(h_orig, int(round(h_orig * roi_y_max)))
    if ry1 - ry0 < 16 or w_orig < 32:
        return None
    crop = rgb[ry0:ry1, :, :]
    ch, cw = crop.shape[:2]

    # Chuẩn hóa kích thước chia hết cho 32 cho DBNet
    target_w = min(640, max(128, (cw // 32) * 32))
    scale = target_w / max(1, cw)
    target_h = max(32, int(round((ch * scale) / 32.0)) * 32)

    qcrop = QImage(crop.data, cw, ch, cw * 3, QImage.Format.Format_RGB888).copy()
    qres = qcrop.scaled(target_w, target_h)
    resized = _qimage_to_rgb_numpy(qres).astype(np.float32)

    # Model ch_PP-OCRv4_det_infer.onnx đã tích hợp lớp chuẩn hóa bên trong, nhận trực tiếp float32 [0..255]
    inp = np.transpose(resized, (2, 0, 1))[None, :, :, :].astype(np.float32)

    out = session.run(None, {input_name: inp})[0]
    prob = out[0, 0]  # [target_h, target_w]
    mask = prob > prob_thresh
    if int(mask.sum()) < 24:
        return None

    # Chiếu theo hàng & cột để gom nhóm dòng phụ đề và loại nhiễu đơn lẻ
    row_counts = mask.sum(axis=1)
    col_counts = mask.sum(axis=0)
    ys = np.where(row_counts >= max(4, int(target_w * 0.025)))[0]
    xs = np.where(col_counts >= 2)[0]
    if len(ys) < 2 or len(xs) < 6:
        return None

    # Quy đổi về tọa độ chuẩn hóa (0..1) của khung hình gốc
    nx1 = max(0.0, float(xs[0]) / target_w - 0.015)
    nx2 = min(1.0, float(xs[-1]) / target_w + 0.015)
    ny1 = roi_y_min + (float(ys[0]) / target_h) * (roi_y_max - roi_y_min) - 0.012
    ny2 = roi_y_min + (float(ys[-1]) / target_h) * (roi_y_max - roi_y_min) + 0.015
    ny1 = max(0.0, min(0.98, ny1))
    ny2 = max(ny1 + 0.03, min(1.0, ny2))
    return (nx1, ny1, max(0.08, nx2 - nx1), max(0.04, ny2 - ny1))


def detect_subtitle_regions_in_video(
    video_path: Path,
    scan_mode: str = "standard",
    roi_y_min: float = 0.62,
    roi_y_max: float = 0.99,
    project_root: Path | None = None,
    cache_root: Path | None = None,
    audio_engine: AudioEngine | None = None,
    on_progress: Callable[[int, str], None] | None = None,
) -> SubtitleDetectResult:
    """Tự động phát hiện vùng phụ đề bằng model PP-OCRv4 DBNet thật trên đĩa + cache kết quả."""
    vpath = Path(video_path)
    if not vpath.is_file():
        return SubtitleDetectResult(message=f"Không tìm thấy video: {vpath}")

    det_model = find_ocr_det_model(project_root)
    if det_model is None:
        return SubtitleDetectResult(message="Chưa cài model OCR (rapidocr-zh). Hãy tải trong Kho Model trước.")

    fps_map = {code: fps for code, _lbl, fps in SCAN_MODES}
    sample_fps = fps_map.get(scan_mode, 1.0)

    # Kiểm tra cache OCR (đổi màu/độ mờ không chạy lại OCR)
    st = vpath.stat()
    ckey = hashlib.md5(f"{vpath.resolve()}|{st.st_size}|{st.st_mtime_ns}|{scan_mode}|{roi_y_min:.2f}|{roi_y_max:.2f}".encode()).hexdigest()[:16]
    cdir = Path(cache_root) if cache_root else (Path(__file__).resolve().parent.parent.parent / "data" / "cache" / "sub_ocr")
    cfile = cdir / f"{ckey}.json"
    if cfile.exists():
        try:
            cached = json.loads(cfile.read_text(encoding="utf-8"))
            regs = [SubMaskRegion.from_dict(r) for r in cached.get("regions", [])]
            return SubtitleDetectResult(
                regions=regs,
                frames_scanned=int(cached.get("frames_scanned", 0)),
                frames_with_sub=int(cached.get("frames_with_sub", 0)),
                from_cache=True,
                message=f"Đã nạp từ cache OCR ({len(regs)} vùng phụ đề).",
            )
        except Exception:
            pass

    if on_progress:
        on_progress(5, "Đang nạp model OCR PP-OCRv4...")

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
        "90",
        "-q:v",
        "4",
        str(frames_dir / "s_%04d.jpg"),
    ]
    subprocess.run(cmd, capture_output=True, check=False, timeout=90, **no_window_kwargs())
    frame_files = sorted(frames_dir.glob("s_*.jpg"))

    boxes: list[tuple[float, float, float, float]] = []
    intervals: list[list[int]] = []
    step_ms = int(round(1000.0 / max(0.1, sample_fps)))

    for idx, fp in enumerate(frame_files):
        img = QImage(str(fp))
        if img.isNull():
            continue
        rgb = _qimage_to_rgb_numpy(img)
        box = _detect_text_box_on_frame(session, input_name, rgb, roi_y_min=roi_y_min, roi_y_max=roi_y_max)
        t_ms = idx * step_ms
        if box is not None:
            boxes.append(box)
            if intervals and t_ms - intervals[-1][1] <= step_ms * 2:
                intervals[-1][1] = t_ms + step_ms
            else:
                intervals.append([max(0, t_ms - step_ms // 2), t_ms + step_ms])
        if on_progress and (idx % 4 == 0 or idx == len(frame_files) - 1):
            pct = 20 + int((idx + 1) / max(1, len(frame_files)) * 75)
            on_progress(min(96, pct), f"Đang quét OCR khung {idx + 1}/{len(frame_files)}...")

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
        # Gom hộp bao ổn định bằng phân vị (tránh lệch bởi 1 khung nhiễu)
        xs1 = [b[0] for b in boxes]
        ys1 = [b[1] for b in boxes]
        xs2 = [b[0] + b[2] for b in boxes]
        ys2 = [b[1] + b[3] for b in boxes]
        gx1 = float(np.percentile(xs1, 10))
        gy1 = float(np.percentile(ys1, 10))
        gx2 = float(np.percentile(xs2, 90))
        gy2 = float(np.percentile(ys2, 90))
        reg = SubMaskRegion(
            name="Vùng phụ đề AI phát hiện",
            x=round(max(0.0, gx1 - 0.015), 4),
            y=round(max(0.0, gy1 - 0.012), 4),
            w=round(min(1.0 - max(0.0, gx1 - 0.015), max(0.12, (gx2 - gx1) + 0.03)), 4),
            h=round(min(1.0 - max(0.0, gy1 - 0.012), max(0.06, (gy2 - gy1) + 0.025)), 4),
            mode="gaussian_blur",
            blur_strength=70.0,
            only_when_detected=True,
            detected_intervals=intervals,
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
        on_progress(100, f"Hoàn tất quét OCR: phát hiện phụ đề ở {len(boxes)}/{len(frame_files)} khung.")

    return SubtitleDetectResult(
        regions=regions,
        frames_scanned=len(frame_files),
        frames_with_sub=len(boxes),
        from_cache=False,
        message=(
            f"Phát hiện vùng phụ đề trên {len(boxes)}/{len(frame_files)} khung hình."
            if regions
            else f"Không phát hiện phụ đề trong vùng quét ({len(frame_files)} khung)."
        ),
    )
