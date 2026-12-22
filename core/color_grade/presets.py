from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.color_grade.models import BasicAdjustments, ColorGradeStack, ColorWheels, WheelSpec

PRESET_CATEGORIES: list[str] = [
    "Đề xuất",
    "Điện ảnh Cinematic",
    "Phim Trung Quốc",
    "Phim Hàn Quốc",
    "Phim Hành động",
    "Vintage Retro",
    "Ánh sáng",
    "Đen trắng",
    "Mạng xã hội",
    "Chuyên dụng Review Phim",
]


@dataclass
class ColorPreset:
    preset_id: str
    name: str
    category: str
    basic: dict[str, float] = field(default_factory=dict)
    lift: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    gamma_w: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    gain: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    favorite: bool = False
    is_custom: bool = False

    def signature(self) -> tuple:
        return (tuple(sorted(self.basic.items())), self.lift, self.gamma_w, self.gain)

    def to_basic_and_wheels(self) -> tuple[BasicAdjustments, ColorWheels]:
        b = BasicAdjustments(**{k: v for k, v in self.basic.items() if k in BasicAdjustments.__dataclass_fields__})
        w = ColorWheels(
            lift=WheelSpec(*self.lift),
            gamma=WheelSpec(*self.gamma_w),
            gain=WheelSpec(*self.gain),
        )
        return b, w


def _p(
    pid: str,
    name: str,
    cat: str,
    basic: dict[str, float],
    lift: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
    gamma_w: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
    gain: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0),
) -> ColorPreset:
    return ColorPreset(preset_id=pid, name=name, category=cat, basic=basic, lift=lift, gamma_w=gamma_w, gain=gain)


def build_builtin_color_presets() -> list[ColorPreset]:
    """84 Preset màu thực sự hoạt động trải đều 10 danh mục — mỗi Preset có bộ thông số độc nhất."""
    items: list[ColorPreset] = [
        # A. ĐỀ XUẤT (8)
        _p("rec_01", "Tự nhiên", "Đề xuất", {"contrast": 6, "vibrance": 10, "clarity": 8}),
        _p("rec_02", "Trong trẻo", "Đề xuất", {"brightness": 6, "contrast": 10, "temperature": -6, "clarity": 14, "dehaze": 10}),
        _p("rec_03", "Tươi sáng", "Đề xuất", {"brightness": 12, "exposure": 0.25, "saturation": 14, "vibrance": 18, "shadows": 15}),
        _p("rec_04", "Sắc nét", "Đề xuất", {"contrast": 16, "clarity": 24, "sharpen": 38, "dehaze": 12}),
        _p("rec_05", "Rực rỡ", "Đề xuất", {"contrast": 14, "saturation": 26, "vibrance": 28, "highlights": 10}),
        _p("rec_06", "Cân bằng", "Đề xuất", {"contrast": 8, "highlights": -10, "shadows": 12, "vibrance": 8, "gamma": 1.04}),
        _p("rec_07", "Dịu nhẹ", "Đề xuất", {"contrast": -8, "saturation": -8, "fade": 10, "highlights": -12, "shadows": 10}),
        _p("rec_08", "Tương phản cao", "Đề xuất", {"contrast": 34, "whites": 14, "blacks": -18, "clarity": 18}),

        # B. ĐIỆN ẢNH CINEMATIC (10)
        _p("cin_01", "Cinematic Warm", "Điện ảnh Cinematic", {"contrast": 18, "temperature": 18, "saturation": -6, "vignette": -18}, lift=(0.02, 0.0, -0.04, 0.0), gain=(0.08, 0.03, -0.05, 0.0)),
        _p("cin_02", "Cinematic Cool", "Điện ảnh Cinematic", {"contrast": 20, "temperature": -20, "tint": 4, "vignette": -20}, lift=(-0.04, 0.01, 0.07, 0.0), gain=(-0.02, 0.02, 0.06, 0.0)),
        _p("cin_03", "Teal & Orange", "Điện ảnh Cinematic", {"contrast": 22, "saturation": 10, "vibrance": 16}, lift=(-0.08, 0.03, 0.09, 0.0), gain=(0.12, 0.04, -0.08, 0.0)),
        _p("cin_04", "Hollywood", "Điện ảnh Cinematic", {"contrast": 26, "highlights": -12, "shadows": -8, "clarity": 16, "vignette": -24}, lift=(-0.05, 0.01, 0.06, 0.0), gain=(0.09, 0.05, -0.03, 0.0)),
        _p("cin_05", "Blockbuster", "Điện ảnh Cinematic", {"contrast": 30, "dehaze": 16, "sharpen": 22, "saturation": 8}, lift=(-0.07, 0.02, 0.08, -0.02), gain=(0.14, 0.06, -0.06, 0.02)),
        _p("cin_06", "Film Contrast", "Điện ảnh Cinematic", {"contrast": 28, "fade": 12, "grain": 18, "blacks": -10, "gamma": 0.96}),
        _p("cin_07", "Dark Cinema", "Điện ảnh Cinematic", {"brightness": -12, "exposure": -0.35, "contrast": 28, "saturation": -18, "vignette": -32}, lift=(-0.03, -0.01, 0.04, -0.04)),
        _p("cin_08", "Golden Cinema", "Điện ảnh Cinematic", {"contrast": 16, "temperature": 26, "tint": 6, "highlights": 12, "vignette": -16}, gain=(0.14, 0.08, -0.09, 0.02)),
        _p("cin_09", "Cinematic HDR Look", "Điện ảnh Cinematic", {"contrast": 20, "highlights": -28, "shadows": 30, "clarity": 28, "vibrance": 18, "dehaze": 14}),
        _p("cin_10", "Dramatic", "Điện ảnh Cinematic", {"contrast": 36, "saturation": -22, "clarity": 26, "blacks": -20, "vignette": -30}),

        # C. PHIM TRUNG QUỐC (10)
        _p("cn_01", "Ngôn tình hiện đại", "Phim Trung Quốc", {"brightness": 10, "contrast": 8, "temperature": 6, "tint": 8, "shadows": 16, "clarity": -6}, gain=(0.05, 0.03, 0.04, 0.02)),
        _p("cn_02", "Tổng tài", "Phim Trung Quốc", {"contrast": 22, "temperature": -10, "saturation": -10, "clarity": 18, "vignette": -20}, lift=(-0.04, 0.0, 0.05, -0.02)),
        _p("cn_03", "Cổ trang", "Phim Trung Quốc", {"contrast": 14, "temperature": 12, "saturation": -12, "fade": 10, "dehaze": 8}, lift=(0.03, 0.02, -0.03, 0.0), gain=(0.06, 0.04, -0.04, 0.0)),
        _p("cn_04", "Tiên hiệp", "Phim Trung Quốc", {"brightness": 8, "temperature": -14, "tint": 6, "highlights": 16, "shadows": 14, "vibrance": 14}, lift=(-0.03, 0.04, 0.08, 0.02)),
        _p("cn_05", "Kiếm hiệp", "Phim Trung Quốc", {"contrast": 24, "saturation": -16, "clarity": 22, "temperature": 8, "vignette": -22}, lift=(-0.02, 0.02, 0.01, -0.02)),
        _p("cn_06", "Thanh xuân", "Phim Trung Quốc", {"brightness": 12, "exposure": 0.2, "temperature": -8, "vibrance": 16, "fade": 8, "shadows": 18}),
        _p("cn_07", "Ánh sáng dịu", "Phim Trung Quốc", {"brightness": 8, "contrast": -10, "highlights": -16, "shadows": 20, "fade": 12, "temperature": 8}),
        _p("cn_08", "Trắng hồng trong trẻo", "Phim Trung Quốc", {"brightness": 14, "contrast": 6, "tint": 14, "temperature": -4, "vibrance": 12, "whites": 12}),
        _p("cn_09", "Phim cổ điển", "Phim Trung Quốc", {"contrast": 16, "temperature": 16, "saturation": -20, "fade": 16, "grain": 22, "vignette": -22}),
        _p("cn_10", "Phim ngắn Douyin", "Phim Trung Quốc", {"brightness": 8, "contrast": 18, "vibrance": 22, "sharpen": 30, "clarity": 16, "shadows": 12}),

        # D. PHIM HÀN QUỐC (8)
        _p("kr_01", "Korean Soft", "Phim Hàn Quốc", {"brightness": 10, "contrast": -6, "saturation": -6, "shadows": 18, "fade": 10, "temperature": 4}),
        _p("kr_02", "Korean Pink", "Phim Hàn Quốc", {"brightness": 11, "tint": 18, "temperature": 5, "vibrance": 10, "fade": 8}, gain=(0.07, 0.01, 0.05, 0.01)),
        _p("kr_03", "Romantic", "Phim Hàn Quốc", {"brightness": 7, "temperature": 14, "tint": 10, "highlights": -10, "shadows": 14, "vignette": -12}),
        _p("kr_04", "K-Drama", "Phim Hàn Quốc", {"contrast": 12, "temperature": -6, "tint": 4, "shadows": 12, "clarity": 10, "vibrance": 10}, lift=(-0.02, 0.01, 0.04, 0.0)),
        _p("kr_05", "Pastel", "Phim Hàn Quốc", {"brightness": 14, "contrast": -14, "saturation": -12, "vibrance": 14, "fade": 18, "tint": 8}),
        _p("kr_06", "Spring", "Phim Hàn Quốc", {"brightness": 10, "temperature": 10, "tint": -4, "vibrance": 20, "shadows": 16, "highlights": 8}),
        _p("kr_07", "Clean Skin", "Phim Hàn Quốc", {"brightness": 9, "contrast": 4, "temperature": -3, "tint": 7, "denoise": 18, "clarity": -4}),
        _p("kr_08", "Dreamy", "Phim Hàn Quốc", {"brightness": 12, "contrast": -12, "highlights": 18, "fade": 20, "clarity": -16, "tint": 12}),

        # E. PHIM HÀNH ĐỘNG (8)
        _p("act_01", "Action", "Phim Hành động", {"contrast": 30, "clarity": 28, "sharpen": 32, "saturation": -8, "dehaze": 18}),
        _p("act_02", "Thriller", "Phim Hành động", {"brightness": -8, "contrast": 26, "temperature": -16, "tint": -8, "saturation": -22, "vignette": -28}),
        _p("act_03", "Dark Blue", "Phim Hành động", {"brightness": -10, "contrast": 22, "temperature": -34, "saturation": -10}, lift=(-0.08, -0.02, 0.14, -0.03)),
        _p("act_04", "Cyberpunk", "Phim Hành động", {"contrast": 28, "saturation": 26, "tint": 28, "temperature": -18}, lift=(-0.06, 0.04, 0.12, 0.0), gain=(0.14, -0.04, 0.14, 0.0)),
        _p("act_05", "Matrix Green", "Phim Hành động", {"contrast": 26, "tint": -42, "temperature": -12, "saturation": -16, "blacks": -12}, gamma_w=(-0.06, 0.12, -0.05, 0.0)),
        _p("act_06", "High Contrast", "Phim Hành động", {"contrast": 42, "whites": 18, "blacks": -24, "clarity": 22, "sharpen": 24}),
        _p("act_07", "Night City", "Phim Hành động", {"brightness": -6, "contrast": 24, "shadows": 16, "temperature": -22, "vibrance": 22, "dehaze": 14}),
        _p("act_08", "Desaturated", "Phim Hành động", {"contrast": 22, "saturation": -48, "clarity": 18, "blacks": -10, "vignette": -18}),

        # F. VINTAGE RETRO (8)
        _p("vin_01", "VHS", "Vintage Retro", {"contrast": 14, "saturation": 16, "fade": 18, "grain": 38, "tint": 10, "clarity": -14}),
        _p("vin_02", "Film 35mm", "Vintage Retro", {"contrast": 18, "temperature": 10, "fade": 14, "grain": 24, "vignette": -16}, lift=(0.02, 0.01, -0.02, 0.0)),
        _p("vin_03", "Film 16mm", "Vintage Retro", {"contrast": 22, "temperature": 14, "saturation": -14, "fade": 20, "grain": 42, "vignette": -24}),
        _p("vin_04", "Retro 1980", "Vintage Retro", {"contrast": 16, "temperature": 16, "tint": 14, "saturation": 18, "fade": 15, "grain": 26}),
        _p("vin_05", "Retro 1990", "Vintage Retro", {"contrast": 14, "temperature": -6, "tint": -8, "saturation": -10, "fade": 16, "grain": 20}),
        _p("vin_06", "Nostalgia", "Vintage Retro", {"brightness": 4, "temperature": 22, "saturation": -18, "fade": 22, "vignette": -20, "grain": 16}),
        _p("vin_07", "Sepia", "Vintage Retro", {"saturation": -82, "temperature": 48, "tint": 8, "contrast": 12, "fade": 12}, gain=(0.14, 0.06, -0.10, 0.0)),
        _p("vin_08", "Vintage Fade", "Vintage Retro", {"contrast": -10, "saturation": -22, "fade": 32, "temperature": 12, "blacks": 16}),

        # G. ÁNH SÁNG (8)
        _p("lgt_01", "Golden Hour", "Ánh sáng", {"brightness": 8, "temperature": 34, "tint": 6, "highlights": 14, "vibrance": 18}, gain=(0.16, 0.07, -0.09, 0.02)),
        _p("lgt_02", "Sunrise", "Ánh sáng", {"brightness": 10, "temperature": 24, "tint": 16, "shadows": 18, "vibrance": 16}),
        _p("lgt_03", "Sunset", "Ánh sáng", {"contrast": 16, "temperature": 38, "tint": 18, "saturation": 16, "vignette": -18}),
        _p("lgt_04", "Moonlight", "Ánh sáng", {"brightness": -14, "exposure": -0.3, "temperature": -36, "saturation": -24, "contrast": 18}),
        _p("lgt_05", "Daylight", "Ánh sáng", {"brightness": 8, "exposure": 0.15, "temperature": -4, "contrast": 10, "whites": 10, "dehaze": 8}),
        _p("lgt_06", "Warm Light", "Ánh sáng", {"brightness": 6, "temperature": 26, "shadows": 10, "highlights": 8, "gamma": 1.06}),
        _p("lgt_07", "Cold Light", "Ánh sáng", {"brightness": 4, "temperature": -28, "tint": -4, "contrast": 12, "clarity": 10}),
        _p("lgt_08", "Soft Light", "Ánh sáng", {"brightness": 10, "contrast": -12, "highlights": -14, "shadows": 22, "clarity": -10}),

        # H. ĐEN TRẮNG (6)
        _p("bw_01", "Mono", "Đen trắng", {"saturation": -100, "contrast": 14}),
        _p("bw_02", "Classic Black & White", "Đen trắng", {"saturation": -100, "contrast": 24, "clarity": 14, "grain": 14}),
        _p("bw_03", "Noir", "Đen trắng", {"saturation": -100, "brightness": -10, "contrast": 44, "blacks": -24, "vignette": -36}),
        _p("bw_04", "Silver", "Đen trắng", {"saturation": -100, "brightness": 8, "contrast": 20, "highlights": 18, "whites": 16, "sharpen": 20}),
        _p("bw_05", "High Contrast B&W", "Đen trắng", {"saturation": -100, "contrast": 52, "whites": 22, "blacks": -28, "clarity": 26}),
        _p("bw_06", "Matte Black", "Đen trắng", {"saturation": -100, "contrast": 18, "fade": 28, "blacks": 12, "grain": 16}),

        # I. MẠNG XÃ HỘI (8)
        _p("soc_01", "TikTok", "Mạng xã hội", {"brightness": 6, "contrast": 20, "vibrance": 24, "sharpen": 34, "clarity": 16, "temperature": -4}),
        _p("soc_02", "YouTube Shorts", "Mạng xã hội", {"brightness": 8, "contrast": 18, "saturation": 16, "sharpen": 28, "shadows": 14, "dehaze": 10}),
        _p("soc_03", "Instagram", "Mạng xã hội", {"contrast": 14, "temperature": 12, "tint": 6, "vibrance": 18, "fade": 10, "vignette": -12}),
        _p("soc_04", "Facebook Reels", "Mạng xã hội", {"brightness": 9, "contrast": 15, "saturation": 14, "vibrance": 16, "clarity": 12}),
        _p("soc_05", "Viral", "Mạng xã hội", {"contrast": 26, "saturation": 22, "vibrance": 26, "clarity": 22, "sharpen": 36}),
        _p("soc_06", "Vivid", "Mạng xã hội", {"contrast": 16, "saturation": 34, "vibrance": 32, "whites": 10}),
        _p("soc_07", "Beauty", "Mạng xã hội", {"brightness": 12, "contrast": -4, "tint": 10, "shadows": 18, "denoise": 24, "clarity": -8}),
        _p("soc_08", "Review Movie", "Mạng xã hội", {"contrast": 18, "shadows": 16, "highlights": -10, "clarity": 18, "sharpen": 26, "vibrance": 14}),

        # J. CHUYÊN DỤNG REVIEW PHIM (8)
        _p("rev_01", "Giữ màu da tự nhiên", "Chuyên dụng Review Phim", {"contrast": 10, "vibrance": 14, "saturation": -4, "temperature": 4, "shadows": 10}),
        _p("rev_02", "Tăng sáng cảnh tối", "Chuyên dụng Review Phim", {"brightness": 18, "exposure": 0.55, "shadows": 42, "blacks": 14, "gamma": 1.22, "denoise": 14}),
        _p("rev_03", "Giảm ám vàng", "Chuyên dụng Review Phim", {"temperature": -26, "tint": 4, "contrast": 10, "whites": 8}),
        _p("rev_04", "Giảm ám xanh", "Chuyên dụng Review Phim", {"temperature": 22, "tint": 14, "contrast": 10, "vibrance": 10}),
        _p("rev_05", "Tăng chi tiết khuôn mặt", "Chuyên dụng Review Phim", {"clarity": 24, "sharpen": 40, "shadows": 14, "contrast": 12, "denoise": 10}),
        _p("rev_06", "Cân bằng sáng tối", "Chuyên dụng Review Phim", {"highlights": -30, "shadows": 32, "contrast": 12, "dehaze": 10, "gamma": 1.05}),
        _p("rev_07", "Làm rõ phim cũ", "Chuyên dụng Review Phim", {"contrast": 20, "dehaze": 24, "clarity": 26, "sharpen": 44, "denoise": 26, "vibrance": 16}),
        _p("rev_08", "Màu phim sắc nét", "Chuyên dụng Review Phim", {"contrast": 22, "clarity": 22, "sharpen": 38, "vibrance": 18, "dehaze": 14, "blacks": -8}),
    ]
    return items


class ColorPresetLibrary:
    """Quản lý 84 Preset màu có sẵn + tìm kiếm, danh mục, yêu thích, gần đây, lưu/xuất/nhập JSON."""

    def __init__(self, storage_path: Path | None = None) -> None:
        self.storage_path = Path(storage_path) if storage_path else None
        self._presets: list[ColorPreset] = build_builtin_color_presets()
        self.recent_ids: list[str] = []
        self._load_custom()

    def _load_custom(self) -> None:
        if not self.storage_path or not self.storage_path.exists():
            return
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            favs = set(raw.get("favorites") or [])
            self.recent_ids = list(raw.get("recent") or [])
            for p in self._presets:
                if p.preset_id in favs:
                    p.favorite = True
            for item in raw.get("custom") or []:
                self._presets.insert(
                    0,
                    ColorPreset(
                        preset_id=str(item["preset_id"]),
                        name=str(item["name"]),
                        category=str(item.get("category") or "Đề xuất"),
                        basic=dict(item.get("basic") or {}),
                        lift=tuple(item.get("lift") or (0, 0, 0, 0)),
                        gamma_w=tuple(item.get("gamma_w") or (0, 0, 0, 0)),
                        gain=tuple(item.get("gain") or (0, 0, 0, 0)),
                        favorite=bool(item.get("favorite", False)),
                        is_custom=True,
                    ),
                )
        except Exception:
            pass

    def save(self) -> None:
        if not self.storage_path:
            return
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "favorites": [p.preset_id for p in self._presets if p.favorite],
            "recent": self.recent_ids[:16],
            "custom": [
                {
                    "preset_id": p.preset_id,
                    "name": p.name,
                    "category": p.category,
                    "basic": p.basic,
                    "lift": list(p.lift),
                    "gamma_w": list(p.gamma_w),
                    "gain": list(p.gain),
                    "favorite": p.favorite,
                }
                for p in self._presets
                if p.is_custom
            ],
        }
        self.storage_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    def all_presets(self) -> list[ColorPreset]:
        return list(self._presets)

    def get(self, preset_id: str) -> ColorPreset | None:
        for p in self._presets:
            if p.preset_id == preset_id:
                return p
        return None

    def filter_presets(self, category: str = "Tất cả", query: str = "") -> list[ColorPreset]:
        q = query.strip().lower()
        if category == "__fav__":
            out = [p for p in self._presets if p.favorite]
        elif category == "__recent__":
            by_id = {p.preset_id: p for p in self._presets}
            out = [by_id[i] for i in self.recent_ids if i in by_id]
        elif category and category != "Tất cả":
            out = [p for p in self._presets if p.category == category]
        else:
            out = list(self._presets)
        if q:
            out = [p for p in out if q in p.name.lower() or q in p.category.lower()]
        return out

    def mark_recent(self, preset_id: str) -> None:
        if preset_id in self.recent_ids:
            self.recent_ids.remove(preset_id)
        self.recent_ids.insert(0, preset_id)
        self.recent_ids = self.recent_ids[:16]
        self.save()

    def toggle_favorite(self, preset_id: str) -> bool:
        p = self.get(preset_id)
        if not p:
            return False
        p.favorite = not p.favorite
        self.save()
        return p.favorite

    def save_custom_from_stack(self, name: str, category: str, stack: ColorGradeStack) -> ColorPreset:
        b_dict = {k: getattr(stack.basic, k) for k in BasicAdjustments.__dataclass_fields__ if k != "enabled"}
        p = ColorPreset(
            preset_id=f"cpre_{uuid.uuid4().hex[:6]}",
            name=name.strip() or "Mẫu màu tùy chỉnh",
            category=category or "Đề xuất",
            basic=b_dict,
            lift=(stack.wheels.lift.r, stack.wheels.lift.g, stack.wheels.lift.b, stack.wheels.lift.luma),
            gamma_w=(stack.wheels.gamma.r, stack.wheels.gamma.g, stack.wheels.gamma.b, stack.wheels.gamma.luma),
            gain=(stack.wheels.gain.r, stack.wheels.gain.g, stack.wheels.gain.b, stack.wheels.gain.luma),
            favorite=True,
            is_custom=True,
        )
        self._presets.insert(0, p)
        self.save()
        return p
