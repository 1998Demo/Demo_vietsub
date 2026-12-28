"""TunVN Smart Sub Remover — Real Offline Inpainting Engines (§05, §06, §14, §15).
- STTNInpaintEngine: Spatial-Temporal Transformer Network (official sttn_det.pth / sttn_auto.pth)
- LaMaInpaintEngine: Big-LaMa TorchScript (official 196 MB big-lama.pt) with ROI Context Cropping
- OpenCVInpaintEngine: Lightweight CPU Telea / Navier-Stokes Inpainting (0 MB weights)
Strictly blends ONLY inside the soft mask so non-subtitle pixels remain 100% untouched."""
import os
from pathlib import Path
import sys
import cv2
import numpy as np


def _crop_roi_box(mask: np.ndarray, pad_ratio=0.75, min_pad=48, align=8):
    """Compute tight context-aware ROI (x0, y0, x1, y1) around non-zero mask pixels (§14)."""
    ys, xs = np.where(mask > 0)
    if ys.size == 0:
        return None
    H, W = mask.shape[:2]
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    bw, bh = x1 - x0, y1 - y0
    px = max(min_pad, int(bw * pad_ratio * 0.5))
    py = max(min_pad, int(bh * pad_ratio))
    rx0 = max(0, x0 - px)
    ry0 = max(0, y0 - py)
    rx1 = min(W, x1 + px)
    ry1 = min(H, y1 + py)
    if align > 1:
        rw = max(align, ((rx1 - rx0 + align - 1) // align) * align)
        rh = max(align, ((ry1 - ry0 + align - 1) // align) * align)
        if rx0 + rw > W:
            rx0 = max(0, W - rw)
        rx1 = min(W, rx0 + rw)
        if ry0 + rh > H:
            ry0 = max(0, H - rh)
        ry1 = min(H, ry0 + rh)
    return rx0, ry0, rx1, ry1


def _blend_masked(orig_bgr: np.ndarray, restored_bgr: np.ndarray, soft_alpha: np.ndarray) -> np.ndarray:
    """Alpha-blend restored pixels strictly inside soft_alpha; outside pixels stay bit-exact."""
    if soft_alpha is None:
        return restored_bgr
    a = soft_alpha[:, :, None]
    out = orig_bgr.astype(np.float32) * (1.0 - a) + restored_bgr.astype(np.float32) * a
    return np.clip(out, 0, 255).astype(np.uint8)


class OpenCVInpaintEngine:
    """Fast CPU Inpainting (Telea / Navier-Stokes) using context ROI cropping (0 MB model)."""

    name = 'OpenCV'

    def __init__(self, method='telea', radius=4):
        self.method = cv2.INPAINT_NS if str(method).lower() == 'ns' else cv2.INPAINT_TELEA
        self.radius = max(2, min(12, int(radius)))

    def inpaint_frame(self, frame_bgr: np.ndarray, mask_u8: np.ndarray, soft_alpha: np.ndarray = None) -> np.ndarray:
        roi = _crop_roi_box(mask_u8, pad_ratio=0.5, min_pad=32, align=1)
        if roi is None:
            return frame_bgr
        x0, y0, x1, y1 = roi
        sub_f = frame_bgr[y0:y1, x0:x1]
        sub_m = (mask_u8[y0:y1, x0:x1] > 0).astype(np.uint8) * 255
        restored = cv2.inpaint(sub_f, sub_m, self.radius, self.method)
        out = frame_bgr.copy()
        sa = soft_alpha[y0:y1, x0:x1] if soft_alpha is not None else (sub_m.astype(np.float32) / 255.0)
        out[y0:y1, x0:x1] = _blend_masked(sub_f, restored, sa)
        return out

    def inpaint_batch(self, frames_bgr, masks_u8, soft_alphas=None):
        return [
            self.inpaint_frame(f, m, soft_alphas[i] if soft_alphas else None)
            for i, (f, m) in enumerate(zip(frames_bgr, masks_u8))
        ]


class LaMaInpaintEngine:
    """Big-LaMa TorchScript Inpainting Engine (official 196 MB big-lama.pt) with ROI cropping."""

    name = 'LaMa'

    def __init__(self, model_path, device='auto'):
        import torch
        self.torch = torch
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise FileNotFoundError(f'Không tìm thấy model LaMa tại: {self.model_path}')
        if device == 'auto':
            self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        else:
            self.device = torch.device(device if (device != 'cuda' or torch.cuda.is_available()) else 'cpu')
        self.model = torch.jit.load(str(self.model_path), map_location=self.device)
        self.model.eval()

    def _run_roi(self, sub_rgb: np.ndarray, sub_m: np.ndarray) -> np.ndarray:
        torch = self.torch
        h, w = sub_rgb.shape[:2]
        # Pad cleanly to multiple of 8 required by LaMa FFC architecture
        ph = (8 - h % 8) % 8
        pw = (8 - w % 8) % 8
        if ph or pw:
            sub_rgb = cv2.copyMakeBorder(sub_rgb, 0, ph, 0, pw, cv2.BORDER_REFLECT_101)
            sub_m = cv2.copyMakeBorder(sub_m, 0, ph, 0, pw, cv2.BORDER_CONSTANT, value=0)

        img_t = torch.from_numpy(sub_rgb.transpose(2, 0, 1)).float().div_(255.0).unsqueeze(0).to(self.device)
        msk_t = torch.from_numpy((sub_m > 0).astype(np.float32)).unsqueeze(0).unsqueeze(0).to(self.device)
        with torch.no_grad():
            res = self.model(img_t, msk_t)
        out = res[0].detach().cpu().numpy().transpose(1, 2, 0)
        # big-lama.pt outputs [0..255] or [0..1] depending on export; auto-normalize safely
        if float(out.max()) <= 1.5:
            out = out * 255.0
        out = np.clip(out[:h, :w], 0, 255).astype(np.uint8)
        return out

    def inpaint_frame(self, frame_bgr: np.ndarray, mask_u8: np.ndarray, soft_alpha: np.ndarray = None) -> np.ndarray:
        roi = _crop_roi_box(mask_u8, pad_ratio=0.90, min_pad=64, align=8)
        if roi is None:
            return frame_bgr
        x0, y0, x1, y1 = roi
        sub_bgr = frame_bgr[y0:y1, x0:x1]
        sub_rgb = cv2.cvtColor(sub_bgr, cv2.COLOR_BGR2RGB)
        sub_m = mask_u8[y0:y1, x0:x1]
        try:
            restored_rgb = self._run_roi(sub_rgb, sub_m)
        except RuntimeError as exc:
            if 'out of memory' in str(exc).lower() and self.device.type == 'cuda':
                self.torch.cuda.empty_cache()
                self.device = self.torch.device('cpu')
                self.model = self.model.to(self.device)
                restored_rgb = self._run_roi(sub_rgb, sub_m)
            else:
                raise
        restored_bgr = cv2.cvtColor(restored_rgb, cv2.COLOR_RGB2BGR)
        out = frame_bgr.copy()
        sa = soft_alpha[y0:y1, x0:x1] if soft_alpha is not None else ((sub_m > 0).astype(np.float32))
        out[y0:y1, x0:x1] = _blend_masked(sub_bgr, restored_bgr, sa)
        return out

    def inpaint_batch(self, frames_bgr, masks_u8, soft_alphas=None):
        return [
            self.inpaint_frame(f, m, soft_alphas[i] if soft_alphas else None)
            for i, (f, m) in enumerate(zip(frames_bgr, masks_u8))
        ]


class STTNInpaintEngine:
    """Spatial-Temporal Transformer Network (STTN Det / STTN Auto) using official VSR checkpoint.
    Uses temporal neighbor & reference frames to reconstruct moving video backgrounds cleanly."""

    name = 'STTN'

    def __init__(self, model_path, app_root=None, device='auto', neighbor_stride=5, ref_length=10):
        import torch
        self.torch = torch
        self.model_path = Path(model_path)
        if not self.model_path.is_file():
            raise FileNotFoundError(f'Không tìm thấy checkpoint STTN tại: {self.model_path}')

        root = Path(app_root) if app_root else Path(__file__).resolve().parents[2]
        sttn_dir = root / 'third_party' / 'video-subtitle-remover' / 'backend' / 'inpaint' / 'sttn'
        if str(sttn_dir) not in sys.path:
            sys.path.insert(0, str(sttn_dir))
        vsr_root = root / 'third_party' / 'video-subtitle-remover'
        if str(vsr_root) not in sys.path:
            sys.path.insert(0, str(vsr_root))

        if 'torchvision' not in sys.modules:
            import importlib.util, types
            if importlib.util.find_spec('torchvision') is None:
                tv_mod = types.ModuleType('torchvision')
                tv_models = types.ModuleType('torchvision.models')
                tv_mod.models = tv_models
                sys.modules['torchvision'] = tv_mod
                sys.modules['torchvision.models'] = tv_models

        from network_sttn import InpaintGenerator

        if device == 'auto':
            self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        else:
            self.device = torch.device(device if (device != 'cuda' or torch.cuda.is_available()) else 'cpu')

        self.in_w, self.in_h = 432, 240
        self.neighbor_stride = max(2, int(neighbor_stride))
        self.ref_length = max(4, int(ref_length))
        self.model = InpaintGenerator().to(self.device)
        ckpt = torch.load(str(self.model_path), map_location='cpu', weights_only=False)
        state = ckpt['netG'] if isinstance(ckpt, dict) and 'netG' in ckpt else ckpt
        self.model.load_state_dict(state)
        self.model.eval()

    def _run_sttn_seq(self, frames_rgb, masks_bin):
        """Run STTN temporal transformer on list of (240,432,3) RGB frames & (240,432) masks."""
        torch = self.torch
        T = len(frames_rgb)
        # Convert directly via numpy -> torch without requiring torchvision
        arr = np.stack(frames_rgb, axis=0).astype(np.float32) / 255.0  # (T, H, W, 3)
        feats = torch.from_numpy(arr.transpose(0, 3, 1, 2)).unsqueeze(0).to(self.device) * 2.0 - 1.0  # (1,T,3,H,W)
        m_arr = np.stack([(m > 0).astype(np.float32) for m in masks_bin], axis=0)  # (T, H, W)
        masks_t = torch.from_numpy(m_arr).unsqueeze(1).unsqueeze(0).to(self.device)  # (1,T,1,H,W)

        comp_frames = [None] * T
        with torch.no_grad():
            enc_in = (feats * (1.0 - masks_t)).view(T, 3, self.in_h, self.in_w)
            enc_f = self.model.encoder(enc_in)
            _, c, fh, fw = enc_f.size()
            enc_f = enc_f.view(1, T, c, fh, fw)

            for f in range(0, T, self.neighbor_stride):
                nbr = list(range(max(0, f - self.neighbor_stride), min(T, f + self.neighbor_stride + 1)))
                refs = [i for i in range(0, T, self.ref_length) if i not in nbr]
                sel = nbr + refs
                pred_feat = self.model.infer(enc_f[0, sel, :, :, :], masks_t[0, sel, :, :, :])
                pred_img = torch.tanh(self.model.decoder(pred_feat[:len(nbr), :, :, :]))
                pred_img = ((pred_img + 1.0) * 127.5).clamp(0, 255).permute(0, 2, 3, 1).detach().cpu().numpy()
                for idx_local, fi in enumerate(nbr):
                    bm = (masks_bin[fi] > 0).astype(np.float32)[:, :, None]
                    cur = pred_img[idx_local] * bm + frames_rgb[fi].astype(np.float32) * (1.0 - bm)
                    if comp_frames[fi] is None:
                        comp_frames[fi] = cur
                    else:
                        comp_frames[fi] = comp_frames[fi] * 0.5 + cur * 0.5

        return [np.clip(cf if cf is not None else frames_rgb[i], 0, 255).astype(np.uint8) for i, cf in enumerate(comp_frames)]

    def inpaint_batch(self, frames_bgr, masks_u8, soft_alphas=None):
        """Temporally inpaint a batch of video frames using a shared context band around the masks."""
        if not frames_bgr:
            return []
        union_mask = np.zeros_like(masks_u8[0])
        for m in masks_u8:
            union_mask = np.maximum(union_mask, m)
        roi = _crop_roi_box(union_mask, pad_ratio=1.1, min_pad=72, align=8)
        if roi is None:
            return [f.copy() for f in frames_bgr]

        x0, y0, x1, y1 = roi
        rw, rh = x1 - x0, y1 - y0
        f_small = [cv2.resize(cv2.cvtColor(f[y0:y1, x0:x1], cv2.COLOR_BGR2RGB), (self.in_w, self.in_h), interpolation=cv2.INTER_AREA) for f in frames_bgr]
        m_small = [cv2.resize(m[y0:y1, x0:x1], (self.in_w, self.in_h), interpolation=cv2.INTER_NEAREST) for m in masks_u8]

        try:
            comp_small = self._run_sttn_seq(f_small, m_small)
        except RuntimeError as exc:
            if 'out of memory' in str(exc).lower() and self.device.type == 'cuda':
                self.torch.cuda.empty_cache()
                self.device = self.torch.device('cpu')
                self.model = self.model.to(self.device)
                comp_small = self._run_sttn_seq(f_small, m_small)
            else:
                raise

        out_frames = []
        for i, (orig, c_sm) in enumerate(zip(frames_bgr, comp_small)):
            comp_bgr = cv2.cvtColor(cv2.resize(c_sm, (rw, rh), interpolation=cv2.INTER_CUBIC), cv2.COLOR_RGB2BGR)
            sa = soft_alphas[i][y0:y1, x0:x1] if soft_alphas is not None else ((masks_u8[i][y0:y1, x0:x1] > 0).astype(np.float32))
            res = orig.copy()
            res[y0:y1, x0:x1] = _blend_masked(orig[y0:y1, x0:x1], comp_bgr, sa)
            out_frames.append(res)
        return out_frames

    def inpaint_frame(self, frame_bgr: np.ndarray, mask_u8: np.ndarray, soft_alpha: np.ndarray = None) -> np.ndarray:
        return self.inpaint_batch([frame_bgr], [mask_u8], [soft_alpha] if soft_alpha is not None else None)[0]


def create_inpaint_engine(model_choice, model_mgr, device='auto', neighbor_stride=5):
    """Instantiate real requested inpainting backend (NEVER silently substitutes Blur!)."""
    ch = (model_choice or 'STTN Det').strip()
    if ch == 'STTN Det':
        return STTNInpaintEngine(model_mgr.model_path('sttn_det'), app_root=model_mgr.root, device=device, neighbor_stride=neighbor_stride)
    if ch == 'STTN Auto':
        return STTNInpaintEngine(model_mgr.model_path('sttn_auto'), app_root=model_mgr.root, device=device, neighbor_stride=neighbor_stride)
    if ch == 'LaMa':
        return LaMaInpaintEngine(model_mgr.model_path('lama'), device=device)
    if ch == 'OpenCV (NS)':
        return OpenCVInpaintEngine(method='ns')
    return OpenCVInpaintEngine(method='telea')
