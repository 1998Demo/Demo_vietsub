from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.text_engine.models import (
    AnimationSpec,
    BackgroundSpec,
    KaraokeSpec,
    MarqueeSpec,
    ShadowSpec,
    StrokeSpec,
    TextLayer,
)

PRESET_CATEGORIES: list[str] = [
    "Thịnh hành",
    "Review phim",
    "TikTok/Reels/Shorts",
    "Phụ đề điện ảnh",
    "Karaoke",
    "Gaming",
    "Tin tức",
    "Quảng cáo",
    "Khuyến mãi",
    "Tiêu đề YouTube",
    "Anime",
    "Neon",
    "3D",
    "Tối giản",
    "Sang trọng",
    "Hài hước",
    "Kinh dị",
    "Công nghệ",
    "Lower Third",
    "Watermark",
]


@dataclass
class TextPreset:
    preset_id: str
    name: str
    category: str
    sample_text: str
    template: TextLayer
    favorite: bool = False
    is_custom: bool = False

    def apply_to(self, target: TextLayer) -> None:
        """Áp dụng toàn bộ kiểu dáng, màu, viền, bóng, nền, chuyển động từ mẫu lên lớp đích (giữ nguyên nội dung & thời gian)."""
        import copy as _copy

        src = self.template
        for attr in (
            "font_family", "font_size", "font_weight", "bold", "italic", "underline", "strikethrough",
            "align_h", "align_v", "letter_spacing", "line_height", "word_spacing",
            "opacity", "color_mode", "color1", "color2", "color3", "gradient_angle",
            "art_effect", "effect_intensity",
        ):
            setattr(target, attr, _copy.deepcopy(getattr(src, attr)))
        target.strokes = _copy.deepcopy(src.strokes)
        target.shadow = _copy.deepcopy(src.shadow)
        target.background = _copy.deepcopy(src.background)
        target.anim_in = _copy.deepcopy(src.anim_in)
        target.anim_loop = _copy.deepcopy(src.anim_loop)
        target.anim_out = _copy.deepcopy(src.anim_out)
        target.marquee = _copy.deepcopy(src.marquee)
        target.karaoke = _copy.deepcopy(src.karaoke)


def _mk(
    pid: str,
    name: str,
    cat: str,
    sample: str,
    **kwargs: Any,
) -> TextPreset:
    layer = TextLayer(name=name, text=sample)
    for k, v in kwargs.items():
        setattr(layer, k, v)
    return TextPreset(preset_id=pid, name=name, category=cat, sample_text=sample, template=layer)


def build_builtin_presets() -> list[TextPreset]:
    """Tạo 60 mẫu chữ thực sự hoạt động trải đều 20 danh mục (mỗi danh mục 3 mẫu chuẩn)."""
    p: list[TextPreset] = []

    # 1. Thịnh hành
    p.append(_mk("tr_1", "Viral Vàng Viền Đen", "Thịnh hành", "CỰC CHÁY!", font_family="Arial", font_size=68, color1="#fde047", strokes=[StrokeSpec(True, "#000000", width=6)], anim_in=AnimationSpec("pop_up", 380)))
    p.append(_mk("tr_2", "Hồng Tím Gradient", "Thịnh hành", "XU HƯỚNG", font_family="Segoe UI", font_size=64, color_mode="linear", color1="#f43f5e", color2="#a855f7", strokes=[StrokeSpec(True, "#ffffff", width=3)], anim_in=AnimationSpec("zoom_in", 420)))
    p.append(_mk("tr_3", "Viên Thuốc Tím", "Thịnh hành", "Đỉnh cao!", font_size=50, color1="#ffffff", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "pill", "#7c3aed", opacity=0.92, radius=24), anim_in=AnimationSpec("bounce_in", 450)))

    # 2. Review phim
    p.append(_mk("rv_1", "Review Phim Vàng Trắng", "Review phim", "Tập 9: Cú Twist!", font_size=56, color1="#fef08a", strokes=[StrokeSpec(True, "#000000", width=5)], shadow=ShadowSpec(True, "hard", "#000000", 135, 5, 2, 0.9), anim_in=AnimationSpec("slide_up", 350)))
    p.append(_mk("rv_2", "Tóm Tắt Phim Nền Đen", "Review phim", "Nam chính lộ thân phận", font_size=46, color1="#ffffff", strokes=[StrokeSpec(True, "#111111", width=2)], background=BackgroundSpec(True, "block", "#09080f", opacity=0.78, radius=8), anim_in=AnimationSpec("fade_in", 300)))
    p.append(_mk("rv_3", "Review Đỏ Gây Cấn", "Review phim", "KHÔNG THỂ TIN NỔI", font_size=62, color_mode="linear", color1="#ef4444", color2="#f97316", strokes=[StrokeSpec(True, "#ffffff", width=4)], art_effect="3d_extrude", anim_in=AnimationSpec("pop_up", 360)))

    # 3. TikTok/Reels/Shorts
    p.append(_mk("tt_1", "TikTok Viền Trắng", "TikTok/Reels/Shorts", "Xem hết mới hiểu", font_size=58, color1="#111827", strokes=[StrokeSpec(True, "#ffffff", width=7)], shadow=ShadowSpec(True, "soft", "#000000", 135, 4, 8, 0.5), anim_in=AnimationSpec("pop_up", 320)))
    p.append(_mk("tt_2", "Shorts Xanh Neon", "TikTok/Reels/Shorts", "BÍ MẬT ĐẰNG SAU", font_size=60, color1="#38bdf8", strokes=[StrokeSpec(True, "#0f172a", width=5)], art_effect="neon", anim_in=AnimationSpec("bounce_in", 400)))
    p.append(_mk("tt_3", "Reels Highlight Vàng", "TikTok/Reels/Shorts", "Điểm nhấn cực gắt", font_size=52, color1="#111111", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "highlight", "#facc15", opacity=0.95, radius=6), anim_in=AnimationSpec("slide_left", 350)))

    # 4. Phụ đề điện ảnh
    p.append(_mk("cn_1", "Điện Ảnh Trắng Thanh", "Phụ đề điện ảnh", "Mọi chuyện chỉ mới bắt đầu.", font_size=42, bold=False, color1="#f8fafc", strokes=[StrokeSpec(True, "#000000", width=2.5)], shadow=ShadowSpec(True, "soft", "#000000", 135, 3, 6, 0.8), letter_spacing=1.2))
    p.append(_mk("cn_2", "Phụ Đề Vàng Cổ Điển", "Phụ đề điện ảnh", "Tôi không còn đường lui nữa.", font_size=44, italic=True, color1="#fde68a", strokes=[StrokeSpec(True, "#1c1917", width=3)], shadow=ShadowSpec(True, "soft", "#000000", 135, 4, 6, 0.85)))
    p.append(_mk("cn_3", "Cinema Letterbox", "Phụ đề điện ảnh", "CHƯƠNG I · KHỞI NGUỒN", font_size=40, color1="#e2e8f0", strokes=[StrokeSpec(False)], letter_spacing=5.0, anim_in=AnimationSpec("fade_in", 650)))

    # 5. Karaoke
    p.append(_mk("kr_1", "Karaoke Vàng Sáng", "Karaoke", "Hát cùng giai điệu này", font_size=54, color1="#ffffff", strokes=[StrokeSpec(True, "#1e1b4b", width=5)], karaoke=KaraokeSpec(True, "#fde047", "#ffffff", 1.15)))
    p.append(_mk("kr_2", "Karaoke Hồng Neon", "Karaoke", "Lời thoại bùng nổ", font_size=56, color1="#ffffff", strokes=[StrokeSpec(True, "#831843", width=5)], art_effect="neon", karaoke=KaraokeSpec(True, "#f43f5e", "#e2e8f0", 1.18)))
    p.append(_mk("kr_3", "Karaoke Song Ngữ", "Karaoke", "Xin chào thế giới", font_size=48, color1="#ffffff", strokes=[StrokeSpec(True, "#000000", width=4)], karaoke=KaraokeSpec(True, "#38bdf8", "#ffffff", 1.12, bilingual_enabled=True, secondary_text="Hello world", secondary_color="#cbd5e1")))

    # 6. Gaming
    p.append(_mk("gm_1", "Esports Glitch Đỏ", "Gaming", "PENTAKILL!", font_size=72, color1="#f43f5e", strokes=[StrokeSpec(True, "#000000", width=5)], art_effect="glitch", anim_loop=AnimationSpec("glitch_random", 900)))
    p.append(_mk("gm_2", "RGB Split Gamer", "Gaming", "LEVEL UP", font_size=70, color1="#ffffff", strokes=[StrokeSpec(True, "#09090b", width=4)], art_effect="rgb_split", anim_in=AnimationSpec("zoom_in", 350)))
    p.append(_mk("gm_3", "Cyber Lục Bảo", "Gaming", "VICTORY", font_size=68, color_mode="linear", color1="#10b981", color2="#06b6d4", strokes=[StrokeSpec(True, "#022c22", width=5)], art_effect="3d_extrude"))

    # 7. Tin tức
    p.append(_mk("nw_1", "Breaking News Đỏ", "Tin tức", "TIN NÓNG TRONG NGÀY · CẬP NHẬT LIÊN TỤC", font_size=36, color1="#ffffff", strokes=[StrokeSpec(False)], marquee=MarqueeSpec(True, "breaking_news", 150.0, bar_enabled=True, bar_color="#111827", bar_title="TIN NÓNG", bar_title_bg="#dc2626")))
    p.append(_mk("nw_2", "Bản Tin Thời Sự Xanh", "Tin tức", "THỜI SỰ 24H", font_size=44, color1="#ffffff", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "block", "#1d4ed8", opacity=0.92, radius=4)))
    p.append(_mk("nw_3", "Chạy Chữ Bản Tin", "Tin tức", "Thông tin mới nhất vừa được cập nhật...", font_size=34, color1="#f8fafc", strokes=[StrokeSpec(False)], marquee=MarqueeSpec(True, "rtl", 130.0, bar_enabled=True, bar_color="#0f172a", bar_title="LIVE", bar_title_bg="#e11d48")))

    # 8. Quảng cáo
    p.append(_mk("ad_1", "Quảng Cáo Vàng Cam", "Quảng cáo", "MUA NGAY HÔM NAY", font_size=64, color_mode="linear", color1="#fbbf24", color2="#f97316", strokes=[StrokeSpec(True, "#431407", width=5)], anim_loop=AnimationSpec("pulse", 1000)))
    p.append(_mk("ad_2", "Nhãn Sản Phẩm Kính Mờ", "Quảng cáo", "Chất lượng cao cấp", font_size=48, color1="#ffffff", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "glass", "#1e1b4b", opacity=0.65, radius=14)))
    p.append(_mk("ad_3", "Banner Ánh Sáng Quét", "Quảng cáo", "ƯU ĐÃI ĐỘC QUYỀN", font_size=58, color1="#ffffff", strokes=[StrokeSpec(True, "#312e81", width=4)], art_effect="light_sweep", anim_loop=AnimationSpec("light_sweep", 1800)))

    # 9. Khuyến mãi
    p.append(_mk("pm_1", "Flash Sale Đỏ Rực", "Khuyến mãi", "GIẢM 50%", font_size=78, color1="#fef08a", strokes=[StrokeSpec(True, "#dc2626", width=7)], background=BackgroundSpec(True, "pill", "#dc2626", opacity=0.95, radius=20), anim_loop=AnimationSpec("heartbeat", 900)))
    p.append(_mk("pm_2", "Tem Deal Sốc", "Khuyến mãi", "DEAL SỐC 99K", font_size=64, color1="#ffffff", strokes=[StrokeSpec(True, "#b91c1c", width=5)], art_effect="comic", anim_in=AnimationSpec("bounce_in", 420)))
    p.append(_mk("pm_3", "Freeship Xanh Ngọc", "Khuyến mãi", "MIỄN PHÍ VẬN CHUYỂN", font_size=48, color1="#ffffff", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "pill", "#059669", opacity=0.92, radius=18)))

    # 10. Tiêu đề YouTube
    p.append(_mk("yt_1", "Thumbnail YouTube Bùng Nổ", "Tiêu đề YouTube", "SỰ THẬT GÂY SỐC!", font_size=82, color_mode="linear", color1="#fde047", color2="#f59e0b", strokes=[StrokeSpec(True, "#000000", width=8)], shadow=ShadowSpec(True, "hard", "#000000", 135, 8, 0, 0.95)))
    p.append(_mk("yt_2", "YouTube Trắng Đỏ Đậm", "Tiêu đề YouTube", "TOP 10 BÍ MẬT", font_size=76, color1="#ffffff", strokes=[StrokeSpec(True, "#dc2626", width=7)], art_effect="3d_extrude"))
    p.append(_mk("yt_3", "YouTube Viền Đôi", "Tiêu đề YouTube", "HƯỚNG DẪN CHI TIẾT", font_size=66, color1="#38bdf8", strokes=[StrokeSpec(True, "#ffffff", width=4), StrokeSpec(True, "#000000", width=9)]))

    # 11. Anime
    p.append(_mk("an_1", "Anime Shonen Lửa", "Anime", "TỐI THƯỢNG KIẾM!", font_size=70, color_mode="linear", color1="#fde047", color2="#ef4444", strokes=[StrokeSpec(True, "#18181b", width=6)], art_effect="fire", skew_x=-10))
    p.append(_mk("an_2", "Anime Sakura Mộng Mơ", "Anime", "Lời hứa mùa xuân", font_size=56, color_mode="linear", color1="#fbcfe8", color2="#f472b6", strokes=[StrokeSpec(True, "#831843", width=4)], art_effect="neon"))
    p.append(_mk("an_3", "Anime Băng Giá", "Anime", "BĂNG PHONG LĨNH VỰC", font_size=64, color_mode="linear", color1="#e0f2fe", color2="#38bdf8", strokes=[StrokeSpec(True, "#0c4a6e", width=5)], art_effect="ice"))

    # 12. Neon
    p.append(_mk("ne_1", "Neon Tím Hồng", "Neon", "NIGHT CITY", font_size=68, color1="#f0abfc", strokes=[StrokeSpec(True, "#d946ef", width=3, glow=True)], art_effect="neon", anim_loop=AnimationSpec("neon_flicker", 1400)))
    p.append(_mk("ne_2", "Neon Xanh Cyan", "Neon", "FUTURE VIBES", font_size=66, color1="#67e8f9", strokes=[StrokeSpec(True, "#06b6d4", width=3, glow=True)], art_effect="neon"))
    p.append(_mk("ne_3", "Bảng Đèn LED", "Neon", "OPEN 24/7", font_size=62, color1="#4ade80", strokes=[StrokeSpec(True, "#16a34a", width=2, glow=True)], art_effect="led"))

    # 13. 3D
    p.append(_mk("d3_1", "3D Nổi Vàng Đỏ", "3D", "SIÊU PHẨM 3D", font_size=74, color_mode="linear", color1="#fde047", color2="#f97316", strokes=[StrokeSpec(True, "#7c2d12", width=4)], art_effect="3d_extrude"))
    p.append(_mk("d3_2", "3D Chrome Kim Loại", "3D", "METALLIC PRO", font_size=72, color1="#e2e8f0", strokes=[StrokeSpec(True, "#334155", width=3)], art_effect="chrome"))
    p.append(_mk("d3_3", "3D Phối Cảnh", "3D", "CINEMA 3D", font_size=70, color_mode="linear", color1="#c084fc", color2="#6366f1", strokes=[StrokeSpec(True, "#1e1b4b", width=4)], art_effect="perspective"))

    # 14. Tối giản
    p.append(_mk("mn_1", "Tối Giản Trắng Sạch", "Tối giản", "Đơn giản là tinh tế", font_size=46, bold=False, color1="#ffffff", strokes=[StrokeSpec(False)], shadow=ShadowSpec(False), letter_spacing=2.0, anim_in=AnimationSpec("fade_in", 500)))
    p.append(_mk("mn_2", "Viền Rỗng Hiện Đại", "Tối giản", "MINIMAL OUTLINE", font_size=60, color1="#ffffff", strokes=[StrokeSpec(True, "#ffffff", width=2.5)], art_effect="outline_only", shadow=ShadowSpec(False)))
    p.append(_mk("mn_3", "Thẻ Đen Mờ Tối Giản", "Tối giản", "Ghi chú ngắn gọn", font_size=40, bold=False, color1="#f1f5f9", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "glass", "#0f172a", opacity=0.55, radius=10)))

    # 15. Sang trọng
    p.append(_mk("lx_1", "Vàng Kim Sang Trọng", "Sang trọng", "LUXURY EDITION", font_size=66, font_family="Times New Roman", color1="#fde68a", strokes=[StrokeSpec(True, "#78350f", width=2.5)], art_effect="gold", letter_spacing=3.5))
    p.append(_mk("lx_2", "Bạc Ánh Kim", "Sang trọng", "PREMIUM COLLECTION", font_size=62, font_family="Times New Roman", color1="#f1f5f9", strokes=[StrokeSpec(True, "#475569", width=2)], art_effect="silver", letter_spacing=3.0))
    p.append(_mk("lx_3", "Phản Chiếu Hoàng Gia", "Sang trọng", "EXCLUSIVE", font_size=64, color1="#fcd34d", strokes=[StrokeSpec(True, "#451a03", width=2)], art_effect="reflection"))

    # 16. Hài hước
    p.append(_mk("fn_1", "Comic Nổ Bóng", "Hài hước", "Ủa gì zợ trời?!", font_size=64, color1="#fde047", strokes=[StrokeSpec(True, "#000000", width=6)], art_effect="comic", anim_loop=AnimationSpec("bounce", 800)))
    p.append(_mk("fn_2", "Cầu Vồng Vui Nhộn", "Hài hước", "Cười xỉu luôn!", font_size=60, color_mode="rainbow", strokes=[StrokeSpec(True, "#ffffff", width=5)], anim_loop=AnimationSpec("wobble_x", 900)))
    p.append(_mk("fn_3", "Sóng Chữ Lầy Lội", "Hài hước", "Ơ kìa anh bạn à~", font_size=56, color1="#fb7185", strokes=[StrokeSpec(True, "#ffffff", width=4)], art_effect="wave", anim_loop=AnimationSpec("wave", 1200)))

    # 17. Kinh dị
    p.append(_mk("hr_1", "Kinh Dị Máu Đỏ", "Kinh dị", "ĐỪNG QUAY LẠI...", font_size=66, color1="#dc2626", strokes=[StrokeSpec(True, "#09090b", width=4)], shadow=ShadowSpec(True, "long", "#450a0a", 135, 10, 12, 0.9), anim_loop=AnimationSpec("shake", 700, intensity=0.6)))
    p.append(_mk("hr_2", "Ma Mị Mờ Ảo", "Kinh dị", "Bóng tối lúc nửa đêm", font_size=54, italic=True, color1="#cbd5e1", strokes=[StrokeSpec(True, "#020617", width=2)], anim_in=AnimationSpec("blur_focus", 900)))
    p.append(_mk("hr_3", "Nhiễu Băng VHS", "Kinh dị", "TÍN HIỆU BỊ MẤT", font_size=58, color1="#f87171", strokes=[StrokeSpec(True, "#000000", width=3)], art_effect="glitch", anim_loop=AnimationSpec("glitch_random", 800)))

    # 18. Công nghệ
    p.append(_mk("tc_1", "AI Tech Xanh Lam", "Công nghệ", "POWERED BY AI", font_size=58, color_mode="linear", color1="#38bdf8", color2="#818cf8", strokes=[StrokeSpec(True, "#0f172a", width=3)], letter_spacing=3.0, anim_in=AnimationSpec("typewriter", 700)))
    p.append(_mk("tc_2", "HUD Ma Trận", "Công nghệ", "SYSTEM ONLINE // 2026", font_size=46, font_family="Consolas", color1="#22c55e", strokes=[StrokeSpec(True, "#052e16", width=2)], background=BackgroundSpec(True, "block", "#020617", opacity=0.75, radius=4)))
    p.append(_mk("tc_3", "Liquid Công Nghệ", "Công nghệ", "NEXT-GEN STUDIO", font_size=62, color_mode="animated", color1="#06b6d4", color2="#a855f7", strokes=[StrokeSpec(True, "#ffffff", width=2)], art_effect="liquid"))

    # 19. Lower Third
    p.append(_mk("lt_1", "Lower Third Hiện Đại", "Lower Third", "Nguyễn Minh · Đạo diễn", font_size=38, pos_x=0.28, pos_y=0.84, align_h="left", color1="#ffffff", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "block", "#7c3aed", color2="#2563eb", gradient=True, opacity=0.92, radius=8), anim_in=AnimationSpec("slide_left", 420)))
    p.append(_mk("lt_2", "Lower Third Kính Mờ", "Lower Third", "Tập 10 · Cao trào", font_size=36, pos_x=0.28, pos_y=0.85, align_h="left", color1="#f8fafc", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "glass", "#1e1b4b", opacity=0.72, radius=10), anim_in=AnimationSpec("reveal_ltr", 450)))
    p.append(_mk("lt_3", "Lower Third Retro", "Lower Third", "PHÂN TÍCH PHIM HAY", font_size=38, pos_x=0.30, pos_y=0.84, align_h="left", color1="#fde047", strokes=[StrokeSpec(True, "#1e1b4b", width=3)], art_effect="retro"))

    # 20. Watermark
    p.append(_mk("wm_1", "Watermark Góc Phải Mờ", "Watermark", "@HVSubOfficial", font_size=30, pos_x=0.85, pos_y=0.08, opacity=45.0, color1="#ffffff", strokes=[StrokeSpec(True, "#000000", width=1.5)], shadow=ShadowSpec(False)))
    p.append(_mk("wm_2", "Watermark Viên Thuốc", "Watermark", "HVSub Review", font_size=28, pos_x=0.14, pos_y=0.08, opacity=75.0, color1="#ffffff", strokes=[StrokeSpec(False)], background=BackgroundSpec(True, "pill", "#7c3aed", opacity=0.65, radius=14)))
    p.append(_mk("wm_3", "CTA Like & Subscribe", "Watermark", "👍 LIKE · 🔔 ĐĂNG KÝ KÊNH", font_size=40, pos_x=0.5, pos_y=0.88, color1="#ffffff", strokes=[StrokeSpec(True, "#991b1b", width=3)], background=BackgroundSpec(True, "pill", "#dc2626", opacity=0.92, radius=20), anim_loop=AnimationSpec("pulse", 1100)))

    return p


class PresetLibrary:
    """Quản lý 60+ mẫu chữ có sẵn + mẫu tùy chỉnh của người dùng + Xuất/Nhập JSON."""

    def __init__(self, custom_file: Path | None = None, storage_path: Path | None = None) -> None:
        eff_file = custom_file or storage_path
        self.custom_file = Path(eff_file) if eff_file else None
        self._presets: list[TextPreset] = build_builtin_presets()
        self._load_custom()

    @property
    def favorites(self) -> set[str]:
        return {p.preset_id for p in self._presets if p.favorite}

    def all_presets(self) -> list[TextPreset]:
        return list(self._presets)

    def filter_by_category(self, category: str = "Tất cả") -> list[TextPreset]:
        if category == "__fav__":
            return self.list_presets(only_favorites=True)
        return self.list_presets(category=category)

    def toggle_favorite(self, preset_id: str) -> bool:
        for p in self._presets:
            if p.preset_id == preset_id:
                p.favorite = not p.favorite
                self._save_custom()
                return p.favorite
        return False

    def save_custom_from_layer(self, name: str, category: str, layer: TextLayer) -> TextPreset:
        return self.save_custom_preset(name, category, layer)

    def export_json(self, out_path: Path) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "preset_id": item.preset_id,
                "name": item.name,
                "category": item.category,
                "sample_text": item.sample_text,
                "favorite": item.favorite,
                "template": item.template.to_dict(),
            }
            for item in self._presets
            if item.is_custom
        ]
        if not payload and self._presets:
            first = self._presets[0]
            payload = [{"preset_id": first.preset_id, "name": first.name, "category": first.category, "sample_text": first.sample_text, "favorite": first.favorite, "template": first.template.to_dict()}]
        p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def import_json(self, json_path: Path) -> int:
        raw = json.loads(Path(json_path).read_text(encoding="utf-8"))
        items = raw if isinstance(raw, list) else [raw]
        count = 0
        for item in items:
            if "template" in item:
                layer = TextLayer.from_dict(item["template"])
                self._presets.insert(
                    0,
                    TextPreset(
                        preset_id=str(item.get("preset_id") or f"imp_{len(self._presets) + 1}"),
                        name=str(item.get("name") or layer.name),
                        category=str(item.get("category") or "Thịnh hành"),
                        sample_text=str(item.get("sample_text") or layer.text[:30]),
                        template=layer,
                        favorite=bool(item.get("favorite", False)),
                        is_custom=True,
                    ),
                )
                count += 1
            elif "text" in item:
                layer = TextLayer.from_dict(item)
                self.save_custom_preset(layer.name, "Thịnh hành", layer)
                count += 1
        self._save_custom()
        return count

    def _load_custom(self) -> None:
        if not self.custom_file or not self.custom_file.exists():
            return
        try:
            items = json.loads(self.custom_file.read_text(encoding="utf-8"))
            for item in items:
                layer = TextLayer.from_dict(item["template"])
                self._presets.append(
                    TextPreset(
                        preset_id=item["preset_id"],
                        name=item["name"],
                        category=item.get("category", "Thịnh hành"),
                        sample_text=item.get("sample_text", layer.text),
                        template=layer,
                        favorite=bool(item.get("favorite", False)),
                        is_custom=True,
                    )
                )
        except Exception:
            pass

    def _save_custom(self) -> None:
        if not self.custom_file:
            return
        self.custom_file.parent.mkdir(parents=True, exist_ok=True)
        customs = [
            {
                "preset_id": p.preset_id,
                "name": p.name,
                "category": p.category,
                "sample_text": p.sample_text,
                "favorite": p.favorite,
                "template": p.template.to_dict(),
            }
            for p in self._presets
            if p.is_custom
        ]
        self.custom_file.write_text(json.dumps(customs, ensure_ascii=False, indent=2), encoding="utf-8")

    def list_presets(self, category: str = "Tất cả", only_favorites: bool = False) -> list[TextPreset]:
        out = self._presets
        if category and category != "Tất cả":
            out = [p for p in out if p.category == category]
        if only_favorites:
            out = [p for p in out if p.favorite]
        return list(out)

    def save_custom_preset(self, name: str, category: str, layer: TextLayer) -> TextPreset:
        preset = TextPreset(
            preset_id=f"custom_{len(self._presets) + 1}",
            name=name.strip() or "Mẫu tùy chỉnh",
            category=category,
            sample_text=layer.text[:30] or name,
            template=layer.clone(name),
            favorite=True,
            is_custom=True,
        )
        self._presets.insert(0, preset)
        self._save_custom()
        return preset

    def export_preset_json(self, layer: TextLayer, out_path: Path) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(layer.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        return p

    def import_preset_json(self, json_path: Path) -> TextLayer:
        data = json.loads(Path(json_path).read_text(encoding="utf-8"))
        return TextLayer.from_dict(data)
