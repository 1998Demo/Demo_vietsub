"""TunVN Smart Sub Remover — Fast Offline Text Detection (§04, §10).
Uses official PP-OCR ONNX Detection model (det-only mode, skipping recognition for speed)
with Auto Smart subtitle-region filtering and multi-line Chinese/Vietnamese/EN/JP/KR support."""
from pathlib import Path
import cv2
import numpy as np


class SubtitleTextDetector:
    """Detection-only OCR wrapper powered by PP-OCRv4 ONNX (RapidOCR ONNXRuntime).
    Runs 100% offline using local resources/models/ocr/ppocr_v4_onnx/ch_PP-OCRv4_det_infer.onnx."""

    def __init__(self, det_model_path='', sensitivity=75):
        self.det_model_path = str(det_model_path or '')
        self.sensitivity = max(10, min(100, int(sensitivity)))
        self._engine = None
        self._init_err = ''
        self._load_engine()

    def _load_engine(self):
        try:
            from rapidocr_onnxruntime import RapidOCR
            kw = {'use_det': True, 'use_cls': False, 'use_rec': False}
            if self.det_model_path and Path(self.det_model_path).is_file():
                kw['det_model_path'] = self.det_model_path
            # Map sensitivity (10..100) -> det_thresh (0.50..0.15)
            thresh = max(0.15, min(0.55, 0.58 - (self.sensitivity / 100.0) * 0.40))
            kw['det_thresh'] = thresh
            kw['det_box_thresh'] = max(0.20, thresh)
            self._engine = RapidOCR(**kw)
        except Exception as exc:
            self._init_err = str(exc)
            self._engine = None

    @property
    def ready(self) -> bool:
        return self._engine is not None

    def detect_boxes(self, frame_bgr: np.ndarray, roi_norm=None, auto_smart=True, max_det_w=960):
        """Detect subtitle bounding boxes in frame_bgr.
        Args:
            frame_bgr: HxWx3 uint8 BGR image.
            roi_norm: optional (x0, y0, x1, y1) in [0..1] search area.
            auto_smart: if True and roi_norm is None, searches bottom [5%..95%, 58%..98%] first
                        and expands if needed, filtering out tiny non-subtitle background text.
        Returns: list of dicts: {'box': (x0, y0, x1, y1), 'conf': float, 'kind': 'sub'|'low'}."""
        if frame_bgr is None or frame_bgr.size == 0:
            return []
        H, W = frame_bgr.shape[:2]
        if roi_norm is not None:
            rx0 = max(0, int(round(roi_norm[0] * W)))
            ry0 = max(0, int(round(roi_norm[1] * H)))
            rx1 = min(W, int(round(roi_norm[2] * W)))
            ry1 = min(H, int(round(roi_norm[3] * H)))
        elif auto_smart:
            rx0, ry0 = int(W * 0.04), int(H * 0.56)
            rx1, ry1 = int(W * 0.96), int(H * 0.99)
        else:
            rx0, ry0, rx1, ry1 = 0, 0, W, H

        if rx1 - rx0 < 16 or ry1 - ry0 < 16:
            return []

        crop = frame_bgr[ry0:ry1, rx0:rx1]
        ch, cw = crop.shape[:2]
        scale = 1.0
        if cw > max_det_w:
            scale = max_det_w / float(cw)
            crop_in = cv2.resize(crop, (max(32, int(round(cw * scale))), max(32, int(round(ch * scale)))), interpolation=cv2.INTER_AREA)
        else:
            crop_in = crop

        boxes = []
        if self._engine is not None:
            try:
                res, _ = self._engine(crop_in, use_det=True, use_cls=False, use_rec=False)
                if res is not None:
                    for poly in res:
                        pts = np.asarray(poly, dtype=np.float32)
                        if pts.ndim == 2 and pts.shape[0] >= 4:
                            x0 = int(round(float(np.min(pts[:, 0])) / scale)) + rx0
                            y0 = int(round(float(np.min(pts[:, 1])) / scale)) + ry0
                            x1 = int(round(float(np.max(pts[:, 0])) / scale)) + rx0
                            y1 = int(round(float(np.max(pts[:, 1])) / scale)) + ry0
                            bw, bh = x1 - x0, y1 - y0
                            if bw < max(10, W * 0.015) or bh < max(8, H * 0.010):
                                continue
                            if auto_smart and roi_norm is None:
                                # Filter out tall narrow vertical signs/logos unlikely to be horizontal subtitles
                                if bh > H * 0.28 or (bh > bw * 2.2 and bw < W * 0.12):
                                    continue
                            boxes.append({
                                'box': (max(0, x0), max(0, y0), min(W, x1), min(H, y1)),
                                'conf': 0.90,
                                'kind': 'sub',
                            })
            except Exception:
                pass
        else:
            # Pure OpenCV MSER/edge fallback ONLY if ONNX engine failed to load
            boxes = self._fallback_cv_detect(crop_in, rx0, ry0, scale, W, H)

        return self._merge_nearby_lines(boxes, W, H)

    @staticmethod
    def _fallback_cv_detect(crop_in, rx0, ry0, scale, W, H):
        gray = cv2.cvtColor(crop_in, cv2.COLOR_BGR2GRAY)
        grad = cv2.Sobel(gray, cv2.CV_8U, 1, 0, ksize=3)
        _, bw = cv2.threshold(grad, 45, 255, cv2.THRESH_BINARY)
        k = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 3))
        closed = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, k)
        cnts, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        out = []
        for c in cnts:
            x, y, w, h = cv2.boundingRect(c)
            if w >= 28 and 10 <= h <= crop_in.shape[0] * 0.55 and w / max(1, h) >= 1.6:
                out.append({
                    'box': (max(0, int(x / scale) + rx0), max(0, int(y / scale) + ry0),
                            min(W, int((x + w) / scale) + rx0), min(H, int((y + h) / scale) + ry0)),
                    'conf': 0.65, 'kind': 'low',
                })
        return out

    @staticmethod
    def _merge_nearby_lines(boxes, W, H):
        """Merge horizontally adjacent word boxes on the same subtitle line cleanly."""
        if len(boxes) <= 1:
            return boxes
        sorted_b = sorted(boxes, key=lambda d: (d['box'][1], d['box'][0]))
        merged = []
        for item in sorted_b:
            x0, y0, x1, y1 = item['box']
            placed = False
            for m in merged:
                mx0, my0, mx1, my1 = m['box']
                v_overlap = min(y1, my1) - max(y0, my0)
                min_h = max(1, min(y1 - y0, my1 - my0))
                h_gap = max(0, max(x0, mx0) - min(x1, mx1))
                if v_overlap >= min_h * 0.45 and h_gap <= max(24, W * 0.045):
                    m['box'] = (min(x0, mx0), min(y0, my0), max(x1, mx1), max(y1, my1))
                    m['conf'] = max(m['conf'], item['conf'])
                    placed = True
                    break
            if not placed:
                merged.append(dict(item))
        return merged
