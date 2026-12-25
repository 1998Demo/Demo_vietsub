from __future__ import annotations

import copy
import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

MASK_MODES: list[tuple[str, str]] = [
    ("gaussian_blur", "01. Làm mờ Gaussian Blur"),
    ("box_blur", "02. Làm mờ Box Blur"),
    ("mosaic", "03. Làm mờ Mosaic"),
    ("pixelate", "04. Làm mờ Pixelate"),
    ("solid_color", "05. Che bằng màu đơn"),
    ("gradient_color", "06. Che bằng màu Gradient"),
    ("dark_translucent", "07. Nền đen bán trong suốt"),
    ("glassmorphism", "08. Nền kính mờ Glassmorphism"),
    ("clone_neighbor", "09. Sao chép vùng nền lân cận"),
    ("custom_png", "10. Che bằng ảnh PNG tùy chỉnh"),
    ("ai_inpaint", "11. Xóa phụ đề bằng AI Inpainting"),
    ("video_inpaint", "12. Phục hồi nền Video Inpainting"),
    ("mask_and_vietsub", "13. Che Sub & chèn phụ đề Việt đồng thời"),
]

MASK_SHAPES: list[tuple[str, str]] = [
    ("rect", "Hình chữ nhật"),
    ("rounded_rect", "Hình chữ nhật bo góc"),
    ("ellipse", "Hình tròn / Elip"),
    ("polygon", "Đa giác (Hình thang/Lục giác)"),
]

AI_QUALITY_MODES: list[tuple[str, str]] = [
    ("migan", "MI-GAN (ONNX) — Xóa nền AI · Nhẹ (CPU/GPU)"),
    ("lama", "LaMa FP32 (ONNX) — Xóa nền AI · Kỹ (Rất mịn)"),
    ("sttn_cuda", "VSR STTN Auto (CUDA) — Xóa sub video liên khung (NVIDIA)"),
]


@dataclass
class SubMaskKeyframe:
    time_ms: int
    value: float
    easing: str = "linear"


@dataclass
class SubMaskRegion:
    """Một vùng che phụ đề độc lập với tọa độ chuẩn hóa (0..1) theo khung hình video gốc."""

    region_id: str = field(default_factory=lambda: f"mask_{uuid.uuid4().hex[:8]}")
    name: str = "Vùng che 01"
    enabled: bool = True
    visible: bool = True
    locked: bool = False

    # Tọa độ & kích thước chuẩn hóa theo video gốc (0..1): mặc định rộng 85%, cao 12%, cách mép dưới 8%
    x: float = 0.075
    y: float = 0.80
    w: float = 0.85
    h: float = 0.12
    rotation: float = 0.0  # -180..180 độ
    shape: str = "rounded_rect"  # rect | rounded_rect | ellipse | polygon

    # Phương pháp & thông số chi tiết
    mode: str = "gaussian_blur"
    blur_strength: float = 65.0  # 0..100%
    opacity: float = 100.0  # 0..100%
    feather: float = 12.0  # 0..100px (tổng)
    feather_top: float = 12.0
    feather_bottom: float = 12.0
    feather_left: float = 12.0
    feather_right: float = 12.0
    corner_radius: float = 8.0  # 0..100px
    padding: float = 0.0  # 0..100px
    mosaic_size: int = 14  # 2..100px

    # Màu sắc & Chỉnh ảnh
    color1: str = "#0d0d12"
    color2: str = "#1f1429"
    gradient_angle: float = 90.0
    brightness: float = 0.0  # -100..100
    contrast: float = 0.0  # -100..100
    saturation: float = 0.0  # -100..100
    png_path: str = ""
    ai_quality: str = "migan"  # migan | lama | sttn_cuda (legacy: fast/balanced/high)

    # Thời gian áp dụng & Fade In/Out
    start_ms: int = 0
    end_ms: int = 600_000
    apply_full_video: bool = True
    fade_in_ms: int = 0
    fade_out_ms: int = 0
    only_when_detected: bool = False
    detected_intervals: list[list[int]] = field(default_factory=list)  # [[s_ms, e_ms], ...]
    detected_boxes: list[list[float]] = field(default_factory=list)  # [[s_ms, e_ms, x, y, w, h], ...] bám theo từng câu

    # Liên kết phụ đề tiếng Việt
    link_vietsub: bool = True
    vietsub_text: str = ""
    auto_fit_height: bool = True

    # Keyframes cho vị trí, kích thước và độ mờ
    keyframes: dict[str, list[SubMaskKeyframe]] = field(default_factory=dict)

    def clone(self, new_name: str | None = None) -> SubMaskRegion:
        dup = copy.deepcopy(self)
        dup.region_id = f"mask_{uuid.uuid4().hex[:8]}"
        dup.name = new_name or f"{self.name} (bản sao)"
        return dup

    def is_active_at(self, time_ms: int) -> bool:
        if not self.enabled or not self.visible:
            return False
        if not self.apply_full_video and not (self.start_ms <= time_ms <= self.end_ms):
            return False
        if self.only_when_detected and self.detected_intervals:
            return any(int(iv[0]) <= time_ms <= int(iv[1]) for iv in self.detected_intervals if len(iv) >= 2)
        return True

    def _interp(self, prop: str, time_ms: int, default: float) -> float:
        kfs = self.keyframes.get(prop)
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
                t = (time_ms - k1.time_ms) / max(1, k2.time_ms - k1.time_ms)
                return k1.value + (k2.value - k1.value) * t
        return default

    def evaluated_rect_and_opacity(self, time_ms: int) -> tuple[float, float, float, float, float]:
        """Trả về (x, y, w, h, opacity_0_1) sau khi nội suy Keyframe, bám biên OCR từng câu & Fade In/Out."""
        bx, by, bw, bh = self.x, self.y, self.w, self.h
        if self.only_when_detected and self.detected_boxes and not any(self.keyframes.get(k) for k in ("x", "y", "w", "h")):
            for box in self.detected_boxes:
                if len(box) >= 6 and int(box[0]) <= time_ms <= int(box[1]):
                    bx, by, bw, bh = float(box[2]), float(box[3]), float(box[4]), float(box[5])
                    break
        ex = max(0.0, min(0.98, self._interp("x", time_ms, bx)))
        ey = max(0.0, min(0.98, self._interp("y", time_ms, by)))
        ew = max(0.02, min(1.0 - ex, self._interp("w", time_ms, bw)))
        eh = max(0.02, min(1.0 - ey, self._interp("h", time_ms, bh)))
        op = max(0.0, min(1.0, self._interp("opacity", time_ms, self.opacity) / 100.0))
        if not self.apply_full_video:
            if self.fade_in_ms > 0 and time_ms < self.start_ms + self.fade_in_ms:
                op *= max(0.0, min(1.0, (time_ms - self.start_ms) / float(self.fade_in_ms)))
            if self.fade_out_ms > 0 and time_ms > self.end_ms - self.fade_out_ms:
                op *= max(0.0, min(1.0, (self.end_ms - time_ms) / float(self.fade_out_ms)))
        return ex, ey, ew, eh, op

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SubMaskRegion:
        d = dict(data)
        raw_kf = d.get("keyframes") or {}
        parsed_kf: dict[str, list[SubMaskKeyframe]] = {}
        for prop, items in raw_kf.items():
            parsed_kf[prop] = [
                SubMaskKeyframe(int(k["time_ms"]), float(k["value"]), str(k.get("easing", "linear")))
                if isinstance(k, dict)
                else k
                for k in items
            ]
        d["keyframes"] = parsed_kf
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in d.items() if k in valid})


@dataclass
class SubMaskPreset:
    preset_id: str
    name: str
    region: SubMaskRegion
    is_custom: bool = False


def build_builtin_mask_presets() -> list[SubMaskPreset]:
    """12 mẫu vùng che có sẵn chuẩn thực chiến cho phim ngang, phim dọc & phim ngắn Trung Quốc."""
    specs: list[tuple[str, str, dict[str, Any]]] = [
        ("bot_10", "Che phụ đề dưới 10%", dict(x=0.06, y=0.88, w=0.88, h=0.10, mode="gaussian_blur", blur_strength=65)),
        ("bot_15", "Che phụ đề dưới 15%", dict(x=0.05, y=0.83, w=0.90, h=0.15, mode="gaussian_blur", blur_strength=70)),
        ("bot_20", "Che phụ đề dưới 20%", dict(x=0.04, y=0.78, w=0.92, h=0.20, mode="gaussian_blur", blur_strength=72)),
        ("bot_25", "Che phụ đề dưới 25%", dict(x=0.04, y=0.73, w=0.92, h=0.25, mode="dark_translucent", opacity=82)),
        ("top_sub", "Che phụ đề phía trên", dict(x=0.06, y=0.03, w=0.88, h=0.12, mode="gaussian_blur", blur_strength=68)),
        ("mid_sub", "Che phụ đề giữa màn hình", dict(x=0.08, y=0.43, w=0.84, h=0.14, mode="glassmorphism", blur_strength=60)),
        ("vert_9_16", "Che phụ đề phim dọc 9:16", dict(x=0.05, y=0.74, w=0.90, h=0.14, mode="gaussian_blur", blur_strength=75, feather_top=18, feather_bottom=18)),
        ("horiz_16_9", "Che phụ đề phim ngang 16:9", dict(x=0.12, y=0.84, w=0.76, h=0.13, mode="gaussian_blur", blur_strength=68)),
        ("cn_short", "Che phụ đề phim ngắn Trung Quốc", dict(x=0.04, y=0.76, w=0.92, h=0.16, mode="clone_neighbor", feather_top=16, feather_bottom=16)),
        ("two_lines", "Che phụ đề hai dòng", dict(x=0.06, y=0.78, w=0.88, h=0.19, mode="mask_and_vietsub", opacity=88)),
        ("dark_glass", "Che nền đen trong suốt", dict(x=0.05, y=0.82, w=0.90, h=0.15, mode="dark_translucent", color1="#0a0a0e", opacity=78, corner_radius=12)),
        ("soft_natural", "Che làm mờ mềm tự nhiên", dict(x=0.06, y=0.82, w=0.88, h=0.14, mode="gaussian_blur", blur_strength=62, feather_top=26, feather_bottom=22, feather_left=20, feather_right=20)),
    ]
    out: list[SubMaskPreset] = []
    for pid, name, kw in specs:
        reg = SubMaskRegion(name=name, **kw)
        out.append(SubMaskPreset(preset_id=pid, name=name, region=reg, is_custom=False))
    return out


class SubMaskPresetLibrary:
    """Quản lý 12 Preset có sẵn + lưu/đổi tên/xóa/xuất/nhập Preset JSON."""

    def __init__(self, storage_path: Path | None = None) -> None:
        self.storage_path = Path(storage_path) if storage_path else None
        self._presets: list[SubMaskPreset] = build_builtin_mask_presets()
        self._load_custom()

    def _load_custom(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            for item in raw:
                self._presets.append(
                    SubMaskPreset(
                        preset_id=str(item["preset_id"]),
                        name=str(item["name"]),
                        region=SubMaskRegion.from_dict(item["region"]),
                        is_custom=True,
                    )
                )
        except Exception:
            pass

    def _save_custom(self) -> None:
        if not self.storage_path:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {"preset_id": p.preset_id, "name": p.name, "region": p.region.to_dict()}
            for p in self._presets
            if p.is_custom
        ]
        self.storage_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def all_presets(self) -> list[SubMaskPreset]:
        return list(self._presets)

    def save_custom(self, name: str, region: SubMaskRegion) -> SubMaskPreset:
        p = SubMaskPreset(
            preset_id=f"custom_mask_{uuid.uuid4().hex[:6]}",
            name=name.strip() or "Mẫu che Sub tùy chỉnh",
            region=region.clone(name.strip() or "Mẫu che Sub"),
            is_custom=True,
        )
        self._presets.insert(0, p)
        self._save_custom()
        return p

    def rename_custom(self, preset_id: str, new_name: str) -> bool:
        for p in self._presets:
            if p.preset_id == preset_id and p.is_custom:
                p.name = new_name.strip() or p.name
                self._save_custom()
                return True
        return False

    def delete_custom(self, preset_id: str) -> bool:
        before = len(self._presets)
        self._presets = [p for p in self._presets if not (p.preset_id == preset_id and p.is_custom)]
        if len(self._presets) != before:
            self._save_custom()
            return True
        return False

    def export_json(self, out_path: Path) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = [{"preset_id": x.preset_id, "name": x.name, "region": x.region.to_dict()} for x in self._presets if x.is_custom]
        if not payload and self._presets:
            first = self._presets[0]
            payload = [{"preset_id": first.preset_id, "name": first.name, "region": first.region.to_dict()}]
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def import_json(self, json_path: Path) -> int:
        raw = json.loads(Path(json_path).read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else [raw]
        count = 0
        for item in items:
            reg_data = item.get("region") if isinstance(item, dict) and "region" in item else item
            if isinstance(reg_data, dict):
                reg = SubMaskRegion.from_dict(reg_data)
                self.save_custom(str(item.get("name") or reg.name), reg)
                count += 1
        return count
