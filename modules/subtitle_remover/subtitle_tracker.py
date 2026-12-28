"""TunVN Smart Sub Remover — Smart Subtitle Tracker (§11).
Combines IoU Matching, Exponential Temporal Smoothing, and Scene-Change Detection
so subtitle removal boxes stay rock-steady without jitter or bleed across scene cuts."""
import cv2
import numpy as np


def _box_iou(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    iw, ih = max(0, ix1 - ix0), max(0, iy1 - iy0)
    inter = iw * ih
    if inter <= 0:
        return 0.0
    ua = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    ub = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(ua + ub - inter)


class SubtitleTracker:
    """Tracks subtitle regions across frames with stable Track IDs and scene-cut resets."""

    def __init__(self, smooth_alpha=0.65, max_missed=2, scene_thresh=0.42):
        self.smooth_alpha = float(smooth_alpha)
        self.max_missed = int(max_missed)
        self.scene_thresh = float(scene_thresh)
        self._next_id = 1
        self._tracks = {}  # tid -> {'box': (x0,y0,x1,y1), 'missed': int, 'conf': float}
        self._prev_hist = None

    def reset(self):
        self._tracks.clear()
        self._prev_hist = None

    def _is_scene_cut(self, frame_bgr: np.ndarray) -> bool:
        if frame_bgr is None or frame_bgr.size == 0:
            return False
        small = cv2.resize(frame_bgr, (96, 54))
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [16, 8], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        cut = False
        if self._prev_hist is not None:
            corr = cv2.compareHist(self._prev_hist, hist, cv2.HISTCMP_CORREL)
            if corr < (1.0 - self.scene_thresh):
                cut = True
        self._prev_hist = hist
        return cut

    def update(self, frame_bgr: np.ndarray, detections, enable_tracking=True):
        """Update active tracks for current frame.
        Returns list of {'track_id': int, 'box': (x0,y0,x1,y1), 'conf': float, 'kind': str}."""
        if not enable_tracking:
            return [
                {'track_id': i + 1, 'box': d['box'], 'conf': d.get('conf', 0.9), 'kind': d.get('kind', 'sub')}
                for i, d in enumerate(detections or [])
            ]

        if self._is_scene_cut(frame_bgr):
            self._tracks.clear()

        dets = list(detections or [])
        matched_tids = set()
        out = []

        for d in dets:
            dbox = d['box']
            best_tid = None
            best_iou = 0.25
            for tid, tr in self._tracks.items():
                if tid in matched_tids:
                    continue
                v = _box_iou(tr['box'], dbox)
                if v > best_iou:
                    best_iou = v
                    best_tid = tid
            if best_tid is not None:
                matched_tids.add(best_tid)
                old = self._tracks[best_tid]['box']
                # Smooth jitter when subtitle stands still; expand immediately if text grows
                a = self.smooth_alpha
                nb = (
                    int(round(old[0] * (1 - a) + dbox[0] * a)),
                    int(round(old[1] * (1 - a) + dbox[1] * a)),
                    int(round(old[2] * (1 - a) + dbox[2] * a)),
                    int(round(old[3] * (1 - a) + dbox[3] * a)),
                )
                # Ensure new box is never clipped smaller than fresh detection
                nb = (min(nb[0], dbox[0]), min(nb[1], dbox[1]), max(nb[2], dbox[2]), max(nb[3], dbox[3]))
                self._tracks[best_tid] = {'box': nb, 'missed': 0, 'conf': d.get('conf', 0.9), 'kind': d.get('kind', 'sub')}
                out.append({'track_id': best_tid, **self._tracks[best_tid]})
            else:
                tid = self._next_id
                self._next_id += 1
                self._tracks[tid] = {'box': dbox, 'missed': 0, 'conf': d.get('conf', 0.9), 'kind': d.get('kind', 'sub')}
                matched_tids.add(tid)
                out.append({'track_id': tid, **self._tracks[tid]})

        # Drop disappeared tracks promptly so clean frames are NEVER smeared (§11)
        for tid in list(self._tracks.keys()):
            if tid not in matched_tids:
                self._tracks[tid]['missed'] += 1
                if self._tracks[tid]['missed'] > self.max_missed:
                    del self._tracks[tid]
        return out
