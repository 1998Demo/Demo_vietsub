"""TunVN Smart Sub Remover — Adaptive Stroke-Aware Mask Generator & Face Protection (§12, §13).
Creates tight masks covering text body, Vietnamese diacritics, dark outlines, and drop shadows
while strictly protecting non-text pixels and detected human faces."""
import cv2
import numpy as np


class AdaptiveMaskGenerator:
    """Generates tight binary + feathered alpha masks from detected subtitle boxes."""

    def __init__(self):
        self._face_cascade = None
        try:
            xml = cv2.data.haarcascades + 'haarcascade_frontalface_default.xml'
            cc = cv2.CascadeClassifier(xml)
            if not cc.empty():
                self._face_cascade = cc
        except Exception:
            self._face_cascade = None

    def detect_faces(self, frame_bgr: np.ndarray):
        """Return list of (x0, y0, x1, y1) face boxes for face-protection (§13)."""
        if self._face_cascade is None or frame_bgr is None or frame_bgr.size == 0:
            return []
        H, W = frame_bgr.shape[:2]
        scale = min(1.0, 480.0 / float(max(W, H)))
        small = cv2.resize(frame_bgr, (max(32, int(W * scale)), max(32, int(H * scale)))) if scale < 1.0 else frame_bgr
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        faces = self._face_cascade.detectMultiScale(gray, scaleFactor=1.15, minNeighbors=4, minSize=(28, 28))
        out = []
        for (x, y, w, h) in faces:
            out.append((int(x / scale), int(y / scale), int((x + w) / scale), int((y + h) / scale)))
        return out

    def build_mask(
        self,
        frame_bgr: np.ndarray,
        boxes,
        expand_px=5,
        expand_l=0,
        expand_r=0,
        expand_t=0,
        expand_b=0,
        feather_px=2,
        remove_outline=True,
        remove_shadow=True,
        protect_faces=True,
        protect_zones=None,
        stroke_tight=False,
    ):
        """Build (binary_mask_u8, soft_alpha_f32, face_overlap_boxes).
        - expand_px is auto-scaled proportionally from 1080p reference width (§12).
        - Pixels outside the mask remain 100% untouched."""
        H, W = frame_bgr.shape[:2]
        mask = np.zeros((H, W), dtype=np.uint8)
        if not boxes:
            return mask, np.zeros((H, W), dtype=np.float32), []

        res_scale = max(0.5, float(W) / 1080.0)
        base_pad = max(1, int(round(expand_px * res_scale)))
        extra_out = max(0, int(round((2 if remove_outline else 0) * res_scale)))
        extra_shd = max(0, int(round((3 if remove_shadow else 0) * res_scale)))

        pl = base_pad + extra_out + int(round(expand_l * res_scale))
        pr = base_pad + extra_out + int(round(expand_r * res_scale))
        pt = base_pad + extra_out + int(round(expand_t * res_scale))
        pb = base_pad + extra_out + extra_shd + int(round(expand_b * res_scale))

        faces = self.detect_faces(frame_bgr) if protect_faces else []
        face_overlaps = []

        for item in boxes:
            x0, y0, x1, y1 = item['box'] if isinstance(item, dict) else item
            # Check face overlap -> tighten padding to preserve face features (§13)
            overlaps_face = False
            for fx0, fy0, fx1, fy1 in faces:
                if min(x1, fx1) > max(x0, fx0) and min(y1, fy1) > max(y0, fy0):
                    overlaps_face = True
                    face_overlaps.append((x0, y0, x1, y1))
                    break
            l_p = max(1, pl // 2) if overlaps_face else pl
            r_p = max(1, pr // 2) if overlaps_face else pr
            t_p = max(1, pt // 2) if overlaps_face else pt
            b_p = max(1, pb // 2) if overlaps_face else pb

            bx0, by0 = max(0, x0 - l_p), max(0, y0 - t_p)
            bx1, by1 = min(W, x1 + r_p), min(H, y1 + b_p)
            if bx1 <= bx0 or by1 <= by0:
                continue

            if stroke_tight and (bx1 - bx0) * (by1 - by0) > 1600:
                roi = frame_bgr[by0:by1, bx0:bx1]
                gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
                # Detect bright text + dark outline via adaptive threshold + gradient
                hi = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 15, -10)
                gx = cv2.Sobel(gray, cv2.CV_8U, 1, 0, ksize=3)
                gy = cv2.Sobel(gray, cv2.CV_8U, 0, 1, ksize=3)
                edges = cv2.threshold(cv2.addWeighted(gx, 0.5, gy, 0.5, 0), 32, 255, cv2.THRESH_BINARY)[1]
                comb = cv2.bitwise_or(hi, edges)
                dk = max(3, int(round((base_pad * 1.4) // 2 * 2 + 1)))
                kern = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (dk, dk))
                closed = cv2.morphologyEx(comb, cv2.MORPH_CLOSE, kern)
                dil = cv2.dilate(closed, kern, iterations=1)
                mask[by0:by1, bx0:bx1] = np.maximum(mask[by0:by1, bx0:bx1], dil)
            else:
                mask[by0:by1, bx0:bx1] = 255

        # Subtract explicit user-defined protect zones (§13, §18)
        for pz in (protect_zones or []):
            px0, py0, px1, py1 = [int(round(v)) for v in pz]
            mask[max(0, py0):min(H, py1), max(0, px0):min(W, px1)] = 0

        # Feather soft blending alpha (exact pixel preservation outside mask)
        f_px = max(0, int(round(feather_px * res_scale)))
        if f_px > 0 and np.any(mask):
            ksize = f_px * 2 + 1
            soft = cv2.GaussianBlur(mask.astype(np.float32) / 255.0, (ksize, ksize), 0)
            # Keep interior solid 1.0, soften outer edge only
            soft = np.clip(np.maximum(mask.astype(np.float32) / 255.0, soft), 0.0, 1.0)
        else:
            soft = (mask > 0).astype(np.float32)

        return mask, soft, face_overlaps
