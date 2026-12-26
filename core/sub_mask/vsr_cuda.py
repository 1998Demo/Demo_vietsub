from __future__ import annotations

import logging
import math
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

_STTN_REL = Path("models") / "inpaint" / "vsr-sttn-auto-cuda" / "infer_model.pth"
_STTN_W = 432
_STTN_H = 240
_PATCHSIZE = [(108, 60), (36, 20), (18, 10), (9, 5)]


def find_sttn_model(project_root: Path | None = None) -> Path | None:
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    p = root / _STTN_REL
    return p if p.is_file() else None


def _has_nvidia_gpu_fast() -> bool:
    """Kiểm tra nhanh GPU NVIDIA không cần import torch (tránh treo khởi động 20s trên UI Thread)."""
    import ctypes
    import importlib.util
    import sys

    if "torch" in sys.modules:
        try:
            return bool(sys.modules["torch"].cuda.is_available())
        except Exception:
            return False
    if importlib.util.find_spec("torch") is None:
        return False
    if sys.platform == "win32":
        try:
            ctypes.WinDLL("nvcuda.dll")
            return True
        except OSError:
            return False
    return False


def is_cuda_available() -> bool:
    try:
        import torch

        return bool(torch.cuda.is_available())
    except Exception:
        return False


def get_sttn_model_status(project_root: Path | None = None) -> tuple[bool, str]:
    import sys

    p = find_sttn_model(project_root)
    if p is None:
        return False, "Chưa cài vsr-sttn-auto-cuda (tải trong Kho Model)"
    if "torch" in sys.modules:
        if not is_cuda_available():
            return False, f"Đã có {p.name} nhưng cần card NVIDIA CUDA + PyTorch CUDA"
        try:
            gpu_name = sys.modules["torch"].cuda.get_device_name(0)
            return True, f"VSR STTN Auto CUDA ({gpu_name})"
        except Exception:
            return True, f"VSR STTN Auto CUDA ({p.name})"
    if not _has_nvidia_gpu_fast():
        return False, f"Đã có {p.name} nhưng cần card NVIDIA CUDA + PyTorch CUDA"
    return True, f"VSR STTN Auto CUDA ({p.name})"


def _build_sttn_network():
    """Kiến trúc STTN InpaintGenerator khớp 100% checkpoint YaoFANGUK/video-subtitle-remover (infer_model.pth)."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class _Deconv(nn.Module):
        def __init__(self, in_ch: int, out_ch: int, kernel_size: int = 3, padding: int = 1) -> None:
            super().__init__()
            self.conv = nn.Conv2d(in_ch, out_ch, kernel_size=kernel_size, stride=1, padding=padding)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            x = F.interpolate(x, scale_factor=2, mode="bilinear", align_corners=True)
            return self.conv(x)

    class _Attention(nn.Module):
        def forward(self, query: torch.Tensor, key: torch.Tensor, value: torch.Tensor) -> torch.Tensor:
            scores = torch.matmul(query, key.transpose(-2, -1)) / math.sqrt(query.size(-1))
            p_attn = F.softmax(scores, dim=-1)
            return torch.matmul(p_attn, value)

    class _MultiHeadedAttention(nn.Module):
        def __init__(self, patchsize: list[tuple[int, int]], d_model: int = 256) -> None:
            super().__init__()
            self.patchsize = patchsize
            self.query_embedding = nn.Conv2d(d_model, d_model, kernel_size=1, padding=0)
            self.value_embedding = nn.Conv2d(d_model, d_model, kernel_size=1, padding=0)
            self.key_embedding = nn.Conv2d(d_model, d_model, kernel_size=1, padding=0)
            self.output_linear = nn.Sequential(
                nn.Conv2d(d_model, d_model, kernel_size=3, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
            )
            self.attention = _Attention()

        def forward(self, x: torch.Tensor, b: int, c: int) -> torch.Tensor:
            bt, _, h, w = x.size()
            t = bt // b
            d_k = c // len(self.patchsize)
            output = []
            _query = self.query_embedding(x)
            _key = self.key_embedding(x)
            _value = self.value_embedding(x)
            for (width, height), query, key, value in zip(
                self.patchsize,
                torch.chunk(_query, len(self.patchsize), dim=1),
                torch.chunk(_key, len(self.patchsize), dim=1),
                torch.chunk(_value, len(self.patchsize), dim=1),
            ):
                out_w, out_h = w // width, h // height
                query = query.view(b, t, d_k, out_h, height, out_w, width)
                query = query.permute(0, 1, 3, 5, 2, 4, 6).contiguous().view(b, t * out_h * out_w, d_k * height * width)
                key = key.view(b, t, d_k, out_h, height, out_w, width)
                key = key.permute(0, 1, 3, 5, 2, 4, 6).contiguous().view(b, t * out_h * out_w, d_k * height * width)
                value = value.view(b, t, d_k, out_h, height, out_w, width)
                value = value.permute(0, 1, 3, 5, 2, 4, 6).contiguous().view(b, t * out_h * out_w, d_k * height * width)
                y = self.attention(query, key, value)
                y = y.view(b, t, out_h, out_w, d_k, height, width)
                y = y.permute(0, 1, 4, 2, 5, 3, 6).contiguous().view(bt, d_k, h, w)
                output.append(y)
            output_cat = torch.cat(output, 1)
            return self.output_linear(output_cat)

    class _FeedForward(nn.Module):
        def __init__(self, d_model: int = 256) -> None:
            super().__init__()
            self.conv = nn.Sequential(
                nn.Conv2d(d_model, d_model, kernel_size=3, padding=2, dilation=2),
                nn.LeakyReLU(0.2, inplace=True),
                nn.Conv2d(d_model, d_model, kernel_size=3, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            return self.conv(x)

    class _TransformerBlock(nn.Module):
        def __init__(self, patchsize: list[tuple[int, int]], hidden: int = 256) -> None:
            super().__init__()
            self.attention = _MultiHeadedAttention(patchsize, d_model=hidden)
            self.feed_forward = _FeedForward(hidden)

        def forward(self, x: dict[str, Any]) -> dict[str, Any]:
            feat, b, c = x["x"], x["b"], x["c"]
            feat = feat + self.attention(feat, b, c)
            feat = feat + self.feed_forward(feat)
            return {"x": feat, "b": b, "c": c}

    class STTNInpaintGenerator(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            channel = 256
            stack_num = 8
            self.transformer = nn.Sequential(*[_TransformerBlock(_PATCHSIZE, hidden=channel) for _ in range(stack_num)])
            self.encoder = nn.Sequential(
                nn.Conv2d(3, 64, kernel_size=3, stride=2, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
                nn.Conv2d(64, 64, kernel_size=3, stride=1, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
                nn.Conv2d(64, 128, kernel_size=3, stride=2, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
                nn.Conv2d(128, channel, kernel_size=3, stride=1, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
            )
            self.decoder = nn.Sequential(
                _Deconv(channel, 128, kernel_size=3, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
                nn.Conv2d(128, 64, kernel_size=3, stride=1, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
                _Deconv(64, 64, kernel_size=3, padding=1),
                nn.LeakyReLU(0.2, inplace=True),
                nn.Conv2d(64, 3, kernel_size=3, stride=1, padding=1),
            )

        def forward(self, masked_frames: torch.Tensor) -> torch.Tensor:
            b, t, c, h, w = masked_frames.size()
            enc_feat = self.encoder(masked_frames.view(b * t, c, h, w))
            _, c_f, h_f, w_f = enc_feat.size()
            trans_feat = self.transformer({"x": enc_feat, "b": b, "c": c_f})["x"]
            output = self.decoder(trans_feat)
            return torch.tanh(output)

    return STTNInpaintGenerator()


class VSRSTTNInpainter:
    """Bộ xóa phụ đề video liên khung VSR STTN Auto chạy trên NVIDIA CUDA (Spatial-Temporal Transformer Network).

    Hỗ trợ 2 chế độ:
    - inpaint_batch(frames_rgb, masks_u8): tái tạo đồng thời chuỗi khung hình lấy bối cảnh liên khung (mượt, ít nhấp nháy) khi Export.
    - inpaint_single_with_history(frame_rgb, mask_u8): giữ bộ đệm trượt 5 khung cho Preview mượt tức thì.
    """

    def __init__(self, model_path: Path | None = None, neighbor_stride: int = 5) -> None:
        self.model_path = model_path or find_sttn_model()
        self.neighbor_stride = max(2, int(neighbor_stride))
        self._model = None
        self._device = None
        self._use_fp16 = False
        self._history: deque[tuple[np.ndarray, np.ndarray]] = deque(maxlen=5)

    def clear_history(self) -> None:
        self._history.clear()

    def _ensure_loaded(self) -> None:
        if self._model is not None:
            return
        if self.model_path is None or not Path(self.model_path).is_file():
            raise FileNotFoundError("Chưa cài model VSR STTN Auto (models/inpaint/vsr-sttn-auto-cuda/infer_model.pth).")
        import torch

        if not torch.cuda.is_available():
            raise RuntimeError("VSR STTN Auto (CUDA) chỉ hỗ trợ card đồ họa NVIDIA có CUDA.")

        self._device = torch.device("cuda:0")
        net = _build_sttn_network()
        ckpt = torch.load(str(self.model_path), map_location="cpu", weights_only=False)
        sd = ckpt["netG"] if isinstance(ckpt, dict) and "netG" in ckpt else ckpt
        net.load_state_dict(sd, strict=True)
        net.to(self._device)
        net.eval()
        # Giữ FP32 để tránh tràn số dot-product lớn trong STTN MultiHeadedAttention (chỉ dùng ~0.7GB VRAM trên RTX 3050)
        self._use_fp16 = False
        self._model = net
        logger.info("Loaded VSR STTN Auto on %s (fp32)", torch.cuda.get_device_name(0))

    @staticmethod
    def _resize_rgb(arr: np.ndarray, w: int, h: int) -> np.ndarray:
        from PIL import Image

        return np.asarray(Image.fromarray(arr).resize((w, h), Image.Resampling.BICUBIC), dtype=np.uint8)

    @staticmethod
    def _resize_mask(msk: np.ndarray, w: int, h: int) -> np.ndarray:
        from PIL import Image

        return np.asarray(Image.fromarray(msk).resize((w, h), Image.Resampling.NEAREST), dtype=np.uint8)

    def _infer_window(self, frames_432: list[np.ndarray], masks_432: list[np.ndarray]) -> list[np.ndarray]:
        import torch

        self._ensure_loaded()
        assert self._model is not None and self._device is not None
        dtype = torch.float16 if self._use_fp16 else torch.float32

        # [T, H, W, 3] -> [1, T, 3, H, W] in [-1, 1]
        f_np = np.stack(frames_432, axis=0).astype(np.float32) / 127.5 - 1.0
        m_np = (np.stack(masks_432, axis=0) > 127).astype(np.float32)  # 1 = vùng xóa

        f_t = torch.from_numpy(f_np).permute(0, 3, 1, 2).unsqueeze(0).to(self._device, dtype=dtype)
        m_t = torch.from_numpy(m_np).unsqueeze(1).unsqueeze(0).to(self._device, dtype=dtype)
        masked = f_t * (1.0 - m_t)

        with torch.no_grad():
            pred = self._model(masked)  # [T, 3, H, W] in [-1, 1]
            pred_clean = torch.nan_to_num(pred.float(), nan=0.0, posinf=1.0, neginf=-1.0).clamp(-1.0, 1.0)
            pred_u8 = ((pred_clean + 1.0) * 127.5).permute(0, 2, 3, 1).cpu().numpy().astype(np.uint8)

        return [pred_u8[i] for i in range(pred_u8.shape[0])]

    def inpaint_crop_single(self, ctx_rgb: np.ndarray, mask_local: np.ndarray) -> np.ndarray:
        """Xóa phụ đề cho 1 khung ngữ cảnh (Preview): dùng bộ đệm trượt 5 khung lân cận."""
        ch, cw = ctx_rgb.shape[:2]
        f_small = self._resize_rgb(ctx_rgb, _STTN_W, _STTN_H)
        m_small = self._resize_mask(mask_local, _STTN_W, _STTN_H)
        self._history.append((f_small, m_small))
        frames_w = [x[0] for x in self._history]
        masks_w = [x[1] for x in self._history]
        preds = self._infer_window(frames_w, masks_w)
        return self._resize_rgb(preds[-1], cw, ch)

    def inpaint_frames_batch(
        self,
        crops_rgb: list[np.ndarray],
        masks_local: list[np.ndarray],
        window_size: int = 10,
    ) -> list[np.ndarray]:
        """Xóa phụ đề theo chuỗi khung hình liên tiếp (Export): tận dụng ngữ cảnh không gian-thời gian STTN."""
        n = len(crops_rgb)
        if n == 0:
            return []
        small_f = [self._resize_rgb(c, _STTN_W, _STTN_H) for c in crops_rgb]
        small_m = [self._resize_mask(m, _STTN_W, _STTN_H) for m in masks_local]

        out_crops: list[np.ndarray] = []
        ws = max(4, min(14, int(window_size)))
        for start in range(0, n, ws):
            end = min(n, start + ws)
            # Bổ sung 1-2 khung tham chiếu xa hơn trong cùng batch để STTN có thêm nền sạch
            ref_indices = list(range(start, end))
            if start > 0:
                ref_indices.append(max(0, start - ws // 2))
            if end < n:
                ref_indices.append(min(n - 1, end + ws // 2))

            win_f = [small_f[i] for i in ref_indices]
            win_m = [small_m[i] for i in ref_indices]
            preds = self._infer_window(win_f, win_m)
            for local_i, orig_i in enumerate(range(start, end)):
                ch, cw = crops_rgb[orig_i].shape[:2]
                out_crops.append(self._resize_rgb(preds[local_i], cw, ch))
        return out_crops
