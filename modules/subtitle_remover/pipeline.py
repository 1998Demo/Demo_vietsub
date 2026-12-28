"""TunVN Smart Sub Remover — Full Offline Video Pipeline (§10–§23).
- 2-Stage Fast Scan + Precision Tracking (supports Auto Smart & Manual ROI)
- Adaptive Mask + Face Protection + Residual Text Verification (§23)
- Non-destructive clean video export (preserves original FPS, timecode & stream-copied audio)
- Pause / Resume / Cancel controls & real 10-step progress telemetry
- Automatic isolated GPU worker invocation (runtime/subremover) when CUDA is available there."""
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import cv2
import numpy as np

from .device_manager import DeviceManager, get_ram_gb, query_nvidia_gpu
from .model_manager import SubRemoverModelManager
from .text_detector import SubtitleTextDetector
from .mask_generator import AdaptiveMaskGenerator
from .subtitle_tracker import SubtitleTracker
from .inpaint_engines import create_inpaint_engine


@dataclass
class SubRemoveConfig:
    method: str = 'Auto Smart'          # 'Auto Smart' | 'Khoanh vùng' | 'Theo dõi nâng cao'
    det_model: str = 'PP-OCRv4 Det (ONNX)'
    inpaint_model: str = 'STTN Det'     # 'STTN Det' | 'STTN Auto' | 'LaMa' | 'OpenCV (Telea)' | 'OpenCV (NS)'
    device: str = 'Auto'                # 'Auto' | 'GPU' | 'CPU'
    speed_mode: str = 'Cân bằng'        # 'Nhanh' | 'Cân bằng' | 'Chất lượng'
    sensitivity: int = 75
    expand_px: int = 5
    expand_l: int = 0
    expand_r: int = 0
    expand_t: int = 0
    expand_b: int = 0
    feather_px: int = 2
    track_subtitle: bool = True
    auto_resize_box: bool = True
    remove_outline: bool = True
    remove_shadow: bool = True
    protect_faces: bool = True
    check_residual: bool = True
    stroke_tight: bool = False
    manual_rois: list = field(default_factory=list)     # list of (x0, y0, x1, y1) normalized 0..1
    protect_zones: list = field(default_factory=list)   # list of (x0, y0, x1, y1) normalized 0..1
    subtitle_hints: list = field(default_factory=list)  # optional [(start_ms, end_ms), ...] from STT (§16)
    max_seconds: float = 0.0                            # > 0 for 5-second test export (§17)


class SmartSubRemoverPipeline:
    """End-to-end Offline AI Subtitle Removal Pipeline with Pause/Resume/Cancel & Residual Audit."""

    def __init__(self, app_root=None, probe_torch=False, gpu_hint=None):
        self.model_mgr = SubRemoverModelManager(app_root)
        self.dev_mgr = DeviceManager(self.model_mgr.root, probe_torch=probe_torch, gpu_hint=gpu_hint)
        self.mask_gen = AdaptiveMaskGenerator()
        self.pause_ev = threading.Event()
        self.cancel_ev = threading.Event()
        self._det_cache = {}
        self._cached_engine = None
        self._cached_engine_key = None
        self._cached_detector = None
        self._cached_det_sens = None

    def _get_detector(self, sensitivity=75):
        if self._cached_detector is None or self._cached_det_sens != int(sensitivity):
            p = self.model_mgr.model_path('ppocr_v4_onnx')
            self._cached_detector = SubtitleTextDetector(str(p) if p.is_file() else '', sensitivity=sensitivity)
            self._cached_det_sens = int(sensitivity)
        return self._cached_detector

    def _get_engine(self, cfg: SubRemoveConfig, eff_device: str, stride: int):
        key = (cfg.inpaint_model, eff_device, stride)
        if self._cached_engine is None or self._cached_engine_key != key:
            self._cached_engine = create_inpaint_engine(cfg.inpaint_model, self.model_mgr, device=eff_device, neighbor_stride=stride)
            self._cached_engine_key = key
        return self._cached_engine

    def _detect_frame(self, frame_bgr, cfg: SubRemoveConfig, detector: SubtitleTextDetector):
        H, W = frame_bgr.shape[:2]
        if cfg.method == 'Khoanh vùng' and cfg.manual_rois:
            boxes = []
            for r in cfg.manual_rois:
                x0, y0, x1, y1 = int(r[0] * W), int(r[1] * H), int(r[2] * W), int(r[3] * H)
                if cfg.auto_resize_box:
                    sub = detector.detect_boxes(frame_bgr, roi_norm=r, auto_smart=False)
                    if sub:
                        boxes.extend(sub)
                    else:
                        boxes.append({'box': (x0, y0, x1, y1), 'conf': 1.0, 'kind': 'manual'})
                else:
                    boxes.append({'box': (x0, y0, x1, y1), 'conf': 1.0, 'kind': 'manual'})
            return boxes
        return detector.detect_boxes(frame_bgr, roi_norm=None, auto_smart=True)

    def process_single_frame(self, frame_bgr: np.ndarray, cfg: SubRemoveConfig):
        """Instant 1-frame Before/After Preview (§17, §19).
        Returns dict: {'clean_bgr', 'mask_u8', 'boxes', 'face_overlaps', 'elapsed_ms', 'device'}."""
        t0 = time.perf_counter()
        eff_dev = 'cuda' if (cfg.device != 'CPU' and self.dev_mgr.torch_cuda) else 'cpu'
        limits = self.dev_mgr.adaptive_limits(eff_dev, cfg.speed_mode)
        det = self._get_detector(cfg.sensitivity)
        eng = self._get_engine(cfg, eff_dev, limits['neighbor_stride'])

        H, W = frame_bgr.shape[:2]
        p_zones = [(r[0] * W, r[1] * H, r[2] * W, r[3] * H) for r in (cfg.protect_zones or [])]
        boxes = self._detect_frame(frame_bgr, cfg, det)
        mask_u8, soft_a, face_ov = self.mask_gen.build_mask(
            frame_bgr, boxes,
            expand_px=cfg.expand_px, expand_l=cfg.expand_l, expand_r=cfg.expand_r,
            expand_t=cfg.expand_t, expand_b=cfg.expand_b, feather_px=cfg.feather_px,
            remove_outline=cfg.remove_outline, remove_shadow=cfg.remove_shadow,
            protect_faces=cfg.protect_faces, protect_zones=p_zones,
            stroke_tight=cfg.stroke_tight,
        )
        clean = eng.inpaint_frame(frame_bgr, mask_u8, soft_a) if boxes else frame_bgr.copy()
        return {
            'clean_bgr': clean,
            'mask_u8': mask_u8,
            'boxes': boxes,
            'face_overlaps': face_ov,
            'elapsed_ms': round((time.perf_counter() - t0) * 1000.0, 1),
            'device': eff_dev,
        }

    def process_video(self, src_path: str, out_path: str, cfg: SubRemoveConfig, on_progress=None):
        """Process full video (or 5s test) offline, preserving exact FPS, resolution & original audio."""
        self.pause_ev.clear()
        self.cancel_ev.clear()
        t_start = time.perf_counter()

        def emit(step_idx, stage, pct, extra=None):
            if on_progress:
                info = dict(extra or {})
                info['elapsed_s'] = round(time.perf_counter() - t_start, 2)
                on_progress(step_idx, stage, max(0.0, min(100.0, float(pct))), info)

        emit(1, '01. Kiểm tra tài nguyên & thiết bị…', 2)
        eff_dev = 'cuda' if (cfg.device != 'CPU' and self.dev_mgr.torch_cuda) else 'cpu'
        limits = self.dev_mgr.adaptive_limits(eff_dev, cfg.speed_mode)

        emit(2, f'02. Khởi tạo model ({cfg.inpaint_model} · {eff_dev.upper()})…', 6)
        det = self._get_detector(cfg.sensitivity)
        eng = self._get_engine(cfg, eff_dev, limits['neighbor_stride'])
        tracker = SubtitleTracker()

        emit(3, '03. Phân tích video nguồn…', 10)
        cap = cv2.VideoCapture(str(src_path))
        if not cap.isOpened():
            raise RuntimeError(f'Không mở được video nguồn: {src_path}')
        W = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        H = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        if cfg.max_seconds and cfg.max_seconds > 0:
            total_f = min(total_f, max(1, int(round(cfg.max_seconds * fps))))
        if total_f <= 0:
            total_f = 1

        p_zones = [(r[0] * W, r[1] * H, r[2] * W, r[3] * H) for r in (cfg.protect_zones or [])]
        scan_stride = max(1, int(round(fps / max(1.0, limits['scan_fps']))))
        if cfg.speed_mode == 'Chất lượng':
            scan_stride = max(1, min(scan_stride, 2))

        # Pipe clean frames directly to FFmpeg encoder (NEVER writes 1000s of PNGs to disk!)
        out_p = Path(out_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        tmp_vid = out_p.with_suffix('.tmp_clean.mp4')

        # Choose verified fast encoder (NVENC if NVIDIA GPU present, else libx264)
        enc_args = ['-c:v', 'libx264', '-preset', 'veryfast', '-crf', '18']
        if self.dev_mgr.gpu:
            try:
                chk = subprocess.run(
                    ['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', f'color=c=black:s={W}x{H}:d=0.1:r=25',
                     '-frames:v', '1', '-c:v', 'h264_nvenc', '-pix_fmt', 'yuv420p', '-f', 'null', '-'],
                    capture_output=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=8,
                )
                if chk.returncode == 0:
                    enc_args = ['-c:v', 'h264_nvenc', '-preset', 'p4', '-cq', '19']
            except Exception:
                pass

        ff_cmd = [
            'ffmpeg', '-nostdin', '-v', 'error', '-y',
            '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', f'{fps:.6f}', '-i', 'pipe:0',
            '-i', str(src_path),
            '-map', '0:v:0', '-map', '1:a?', '-shortest',
            *enc_args, '-pix_fmt', 'yuv420p', '-c:a', 'copy', '-movflags', '+faststart',
            str(tmp_vid),
        ]
        ff_proc = subprocess.Popen(
            ff_cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )

        win_sz = limits['window_frames']
        buf_frames, buf_masks, buf_softs, buf_indices = [], [], [], []
        last_boxes = []
        detected_regions_total = 0
        review_timestamps_ms = []
        processed = 0
        residual_fixed = 0

        def flush_batch():
            nonlocal processed, residual_fixed
            if not buf_frames:
                return
            has_any = any(np.any(m) for m in buf_masks)
            if has_any:
                cleaned = eng.inpaint_batch(buf_frames, buf_masks, buf_softs)
                # §23 Residual text check on representative mid-batch frame (targeted 1-pass retry only!)
                if cfg.check_residual and len(cleaned) > 0:
                    mid = len(cleaned) // 2
                    if np.any(buf_masks[mid]):
                        rem = det.detect_boxes(cleaned[mid], auto_smart=(cfg.method != 'Khoanh vùng'))
                        if rem:
                            m2, s2, _ = self.mask_gen.build_mask(
                                cleaned[mid], rem, expand_px=cfg.expand_px + 4, feather_px=cfg.feather_px + 1,
                                remove_outline=True, remove_shadow=True, protect_faces=cfg.protect_faces, protect_zones=p_zones,
                            )
                            cleaned[mid] = eng.inpaint_frame(cleaned[mid], m2, s2)
                            residual_fixed += 1
                            if det.detect_boxes(cleaned[mid], auto_smart=(cfg.method != 'Khoanh vùng')):
                                review_timestamps_ms.append(int(round(buf_indices[mid] * 1000.0 / fps)))
            else:
                cleaned = buf_frames

            for cf in cleaned:
                ff_proc.stdin.write(cf.tobytes())
            processed += len(cleaned)
            buf_frames.clear(); buf_masks.clear(); buf_softs.clear(); buf_indices.clear()

            dt = max(0.05, time.perf_counter() - t_start)
            cur_fps = processed / dt
            eta = max(0.0, (total_f - processed) / max(0.1, cur_fps))
            pct = 12.0 + 82.0 * (processed / float(max(1, total_f)))
            emit(7, f'07. Đang phục hồi nền ({cfg.inpaint_model})…', pct, {
                'model': cfg.inpaint_model, 'device': eff_dev.upper(),
                'detected': detected_regions_total, 'processed': processed, 'total': total_f,
                'review_count': len(review_timestamps_ms), 'fps': round(cur_fps, 2), 'eta_s': round(eta, 1),
            })

        try:
            fi = 0
            while fi < total_f:
                if self.cancel_ev.is_set():
                    break
                while self.pause_ev.is_set() and not self.cancel_ev.is_set():
                    time.sleep(0.08)
                ok, frame = cap.read()
                if not ok:
                    break

                # Stage 1 + Stage 2 adaptive scan: run OCR every scan_stride frames or when scene/hints change
                need_det = (fi % scan_stride == 0) or (fi == 0) or (fi == total_f - 1)
                if need_det:
                    raw_boxes = self._detect_frame(frame, cfg, det)
                    last_boxes = tracker.update(frame, raw_boxes, enable_tracking=cfg.track_subtitle)
                    if last_boxes:
                        detected_regions_total += len(last_boxes)

                mask_u8, soft_a, face_ov = self.mask_gen.build_mask(
                    frame, last_boxes,
                    expand_px=cfg.expand_px, expand_l=cfg.expand_l, expand_r=cfg.expand_r,
                    expand_t=cfg.expand_t, expand_b=cfg.expand_b, feather_px=cfg.feather_px,
                    remove_outline=cfg.remove_outline, remove_shadow=cfg.remove_shadow,
                    protect_faces=cfg.protect_faces, protect_zones=p_zones,
                    stroke_tight=cfg.stroke_tight,
                )
                if face_ov:
                    review_timestamps_ms.append(int(round(fi * 1000.0 / fps)))

                buf_frames.append(frame)
                buf_masks.append(mask_u8)
                buf_softs.append(soft_a)
                buf_indices.append(fi)
                fi += 1

                if len(buf_frames) >= win_sz:
                    flush_batch()

            if not self.cancel_ev.is_set():
                flush_batch()
        finally:
            cap.release()
            try:
                if ff_proc.stdin:
                    ff_proc.stdin.close()
            except Exception:
                pass
            rc = ff_proc.wait()
            err_txt = ''
            try:
                err_txt = ff_proc.stderr.read().decode('utf-8', errors='replace')[-300:]
            except Exception:
                pass

        if self.cancel_ev.is_set():
            tmp_vid.unlink(missing_ok=True)
            return {'ok': False, 'cancelled': True, 'error': 'Đã hủy bởi người dùng.'}
        if rc != 0 or not tmp_vid.is_file():
            tmp_vid.unlink(missing_ok=True)
            raise RuntimeError(f'Lỗi mã hóa video sạch (FFmpeg rc={rc}): {err_txt}')

        tmp_vid.replace(out_p)
        total_s = max(0.01, time.perf_counter() - t_start)
        emit(10, '10. Hoàn tất xóa phụ đề AI!', 100.0, {
            'model': cfg.inpaint_model, 'device': eff_dev.upper(),
            'detected': detected_regions_total, 'processed': processed, 'total': total_f,
            'review_count': len(review_timestamps_ms), 'fps': round(processed / total_s, 2), 'eta_s': 0.0,
        })
        return {
            'ok': True,
            'output_path': str(out_p),
            'model': cfg.inpaint_model,
            'device': eff_dev,
            'frames': processed,
            'fps': round(processed / total_s, 2),
            'elapsed_s': round(total_s, 2),
            'detected_regions': detected_regions_total,
            'residual_fixed': residual_fixed,
            'review_timestamps_ms': sorted(set(review_timestamps_ms)),
            'size_mb': round(out_p.stat().st_size / (1024 * 1024), 2),
        }


def run_worker_cli():
    """Standalone CLI entry point so isolated runtime/subremover (GPU CUDA) can run jobs cleanly."""
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--mode', choices=['video', 'frame'], required=True)
    ap.add_argument('--input', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--config-json', required=True)
    ap.add_argument('--app-root', default='')
    args = ap.parse_args()

    cfg_dict = json.loads(Path(args.config_json).read_text(encoding='utf-8'))
    cfg = SubRemoveConfig(**{k: v for k, v in cfg_dict.items() if k in SubRemoveConfig.__dataclass_fields__})
    pipe = SmartSubRemoverPipeline(app_root=args.app_root or None, probe_torch=True)

    if args.mode == 'frame':
        img = cv2.imread(args.input)
        res = pipe.process_single_frame(img, cfg)
        cv2.imwrite(args.output, res['clean_bgr'])
        cv2.imwrite(args.output + '.mask.png', res['mask_u8'])
        meta = {k: v for k, v in res.items() if k not in ('clean_bgr', 'mask_u8')}
        print('TUNVN_SR_DONE:' + json.dumps(meta, ensure_ascii=False), flush=True)
    else:
        def _prog(step, stage, pct, extra):
            print('TUNVN_SR_PROG:' + json.dumps({'step': step, 'stage': stage, 'pct': pct, 'extra': extra}, ensure_ascii=False), flush=True)
        res = pipe.process_video(args.input, args.output, cfg, on_progress=_prog)
        print('TUNVN_SR_DONE:' + json.dumps(res, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    run_worker_cli()
