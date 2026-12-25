from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


# 4 chế độ dựng & đồng bộ (lưới 2x2)
BUILD_MODES: list[tuple[str, str, str]] = [
    (
        "fixed_frame",
        "Khung hình cố định",
        "Giữ nguyên tốc độ video gốc, cắt/bỏ cảnh theo nhịp lời kể, ưu tiên giữ chất lượng hình ảnh.",
    ),
    (
        "stretch_to_voice",
        "Co giãn hình theo giọng",
        "Đo thời lượng thực tế từng câu giọng đọc, tự co giãn tốc độ cảnh trong giới hạn cho phép.",
    ),
    (
        "cumulative_segments",
        "Phân đoạn tích lũy (Khuyên dùng)",
        "Chia phim nhiều phân đoạn, lưu tiến trình & giữ nhất quán nhân vật, dễ tiếp tục khi gián đoạn.",
    ),
    (
        "smart_cut",
        "Cắt thông minh nâng cao",
        "Phát hiện chuyển cảnh, ưu tiên nhân vật & hành động liên quan, tránh cảnh lặp hoặc quá tối.",
    ),
]

CONTENT_GENRES: list[str] = [
    "Tự động nhận diện",
    "Phim ngắn Trung Quốc",
    "Tổng tài",
    "Ngôn tình",
    "Trọng sinh",
    "Xuyên không",
    "Cổ trang",
    "Tiên hiệp",
    "Tu tiên",
    "Kiếm hiệp",
    "Hành động",
    "Võ thuật",
    "Tình cảm",
    "Gia đình",
    "Tâm lý xã hội",
    "Hài hước",
    "Trinh thám",
    "Kinh dị",
    "Sinh tồn",
    "Khoa học viễn tưởng",
    "Anime",
    "Hoạt hình",
    "Phim tài liệu",
    "Tùy chỉnh",
]

SPEECH_LANGUAGES: list[str] = [
    "Tự động nhận diện",
    "Theo ngôn ngữ nguồn chung",
    "Tiếng Trung",
    "Tiếng Anh",
    "Tiếng Nhật",
    "Tiếng Hàn",
    "Tiếng Việt",
    "Ngôn ngữ khác",
]

REVIEW_LANGUAGES: list[str] = [
    "Tiếng Việt",
    "Tiếng Anh",
    "Tiếng Trung",
    "Tiếng Nhật",
    "Tiếng Hàn",
]

REVIEW_DURATIONS: list[tuple[str, str]] = [
    ("30s", "30 giây"),
    ("60s", "60 giây"),
    ("3m", "3 phút"),
    ("5m", "5 phút"),
    ("10m", "10 phút"),
    ("15m", "15 phút"),
    ("20m", "20 phút"),
    ("auto", "Tự động"),
    ("custom", "Tùy chỉnh"),
]

EXPORT_FPS_OPTIONS: list[tuple[int, str]] = [
    (0, "Theo video gốc"),
    (24, "24 FPS"),
    (25, "25 FPS"),
    (30, "30 FPS"),
    (50, "50 FPS"),
    (60, "60 FPS"),
]

MOTION_SMOOTH_MODES: list[tuple[str, str]] = [
    ("original", "Giữ nguyên video gốc"),
    ("cfr_standard", "CFR tiêu chuẩn (Khuyên dùng khi cần FPS cố định)"),
    ("frame_blend", "Frame Blending (Làm mượt khung hình)"),
    ("optical_flow", "Optical Flow (Nội suy chuyển động FFmpeg)"),
    ("ai_rife", "AI RIFE (Chỉ bật khi đã cài model RIFE)"),
]

ASPECT_RATIOS: list[tuple[str, str]] = [
    ("original", "Theo video gốc"),
    ("16:9", "16:9 YouTube"),
    ("9:16", "9:16 TikTok / Shorts"),
    ("1:1", "1:1 Vuông"),
    ("4:5", "4:5 Dọc Facebook/IG"),
    ("21:9", "21:9 Điện ảnh"),
    ("custom", "Tùy chỉnh"),
]

PROMPT_VARIABLES: list[str] = [
    "{ten_phim}",
    "{ten_kenh}",
    "{so_tap}",
    "{the_loai}",
    "{nhan_vat}",
    "{noi_dung}",
    "{ngon_ngu}",
    "{van_phong}",
    "{thoi_luong}",
    "{toc_do_doc}",
]

# Khả năng thực tế của từng nhà cung cấp AI
PROVIDER_CAPABILITIES: dict[str, list[str]] = {
    "gemini": ["video", "image", "subtitle", "script", "summary", "context"],
    "gemini_web": ["image", "subtitle", "script", "summary", "context"],
    "openai": ["image", "subtitle", "script", "summary", "context"],
    "anthropic": ["image", "subtitle", "script", "summary", "context"],
    "deepseek": ["subtitle", "script", "summary", "context"],
    "grok": ["image", "subtitle", "script", "summary", "context"],
    "qwen": ["subtitle", "script", "summary", "context"],
    "openrouter": ["image", "subtitle", "script", "summary", "context"],
    "ollama": ["subtitle", "script", "summary", "context"],
    "google_translate": ["subtitle"],
}


@dataclass(frozen=True)
class ReviewStyleSpec:
    id: str
    name: str
    short_desc: str
    prompt_directive: str


DEMO98_PRESET_PROMPT = (
    "Bạn là Reviewer của kênh {ten_kenh} chuyên Review phim ngắn Trung Quốc bằng {ngon_ngu} theo phong cách "
    "Reviewer xen hài hước, nhịp kể nhanh vừa phải, tự nhiên, cuốn hút, phù hợp giọng đọc TTS.\n"
    "Cấu trúc bắt buộc:\n"
    "1. Hook mở đầu cực mạnh trong 3–5 giây (không chào dài dòng).\n"
    "2. Giới thiệu tình huống đặc biệt & nhân vật chính ({nhan_vat}).\n"
    "3. Dẫn dắt diễn biến, mâu thuẫn, cao trào và tình tiết bất ngờ đúng cốt truyện gốc.\n"
    "4. Xen bình luận dí dỏm mang góc nhìn riêng.\n"
    "5. Kết thúc mở hoặc dẫn sang tập tiếp theo, kèm câu hỏi khuyến khích bình luận.\n"
    "Quy tắc: không bịa tình tiết/nhân vật, giữ nhất quán tên nhân vật, không lặp ý, câu văn ngắn gọn dễ đọc TTS."
)

# 21 phong cách Review thực sự khác nhau (20 phong cách chuẩn + Preset riêng Demo98 Review)
REVIEW_STYLE_LIBRARY: list[ReviewStyleSpec] = [
    ReviewStyleSpec(
        "demo98_review",
        "Demo98 Review ★",
        "Reviewer xen hài hước cho phim ngắn Trung Quốc · Hook 3–5s, chuẩn nhịp TTS.",
        DEMO98_PRESET_PROMPT,
    ),
    ReviewStyleSpec(
        "auto_detect",
        "Tự nhận diện",
        "AI tự chọn giọng kể phù hợp nhất với thể loại và nhịp phim.",
        "Tự phân tích thể loại và tông màu phim để chọn văn phong kể chuyện tự nhiên, cuốn hút nhất.",
    ),
    ReviewStyleSpec(
        "reviewer",
        "Reviewer",
        "Gần gũi, có nhận xét, cá tính và góc nhìn riêng.",
        "Kể theo ngôi thứ nhất gần gũi như một Reviewer chuyên nghiệp, có nhận định sắc sảo và cá tính rõ nét.",
    ),
    ReviewStyleSpec(
        "storytelling",
        "Storytelling",
        "Kể chuyện liền mạch, làm rõ động cơ nhân vật.",
        "Tập trung kể chuyện mạch lạc, xâu chuỗi nhân quả và giải thích rõ động cơ từng nhân vật.",
    ),
    ReviewStyleSpec(
        "cinematic",
        "Cinematic",
        "Cô đọng, giàu cảm xúc, có nhịp nghỉ điện ảnh.",
        "Câu văn cô đọng, giàu hình ảnh và cảm xúc điện ảnh, dùng dấu ngắt nhịp hợp lý cho giọng đọc trầm ấm.",
    ),
    ReviewStyleSpec(
        "funny",
        "Hài hước",
        "Duyên dáng, vui vẻ, hài đúng tình huống.",
        "Dùng ngôn từ trẻ trung, cà khịa duyên dáng đúng tình huống hài nhưng không làm mất mạch truyện.",
    ),
    ReviewStyleSpec(
        "historical",
        "Cổ trang – Lịch sử",
        "Đúng bối cảnh thời đại, nhất quán cách xưng hô.",
        "Dùng từ ngữ chuẩn cổ trang/lịch sử, giữ nhất quán xưng hô (hoàng thượng, vương gia, thần thiếp, tại hạ).",
    ),
    ReviewStyleSpec(
        "reviewer_funny",
        "Reviewer xen hài hước",
        "Kể chuyện tự nhiên, xen bình luận dí dỏm.",
        "Dẫn chuyện tự nhiên, xen kẽ những câu bình luận dí dỏm giúp người xem giải trí và muốn xem tiếp.",
    ),
    ReviewStyleSpec(
        "anime_hype",
        "Anime cuốn hút",
        "Giọng kể trẻ trung, chuẩn tên riêng và thuật ngữ.",
        "Nhịp kể sôi nổi, trẻ trung, giữ đúng tên riêng nhân vật và thuật ngữ đặc trưng của Anime.",
    ),
    ReviewStyleSpec(
        "anime_romcom",
        "Anime tình cảm",
        "Ngọt ngào, nhẹ nhàng, phù hợp Romcom.",
        "Văn phong nhẹ nhàng, ngọt ngào, nhấn mạnh phản ứng dễ thương và cảm xúc rung động của nhân vật.",
    ),
    ReviewStyleSpec(
        "cultivation",
        "Tu tiên – Nhiệt huyết",
        "Chuẩn cảnh giới, công pháp và chiêu thức.",
        "Nhịp kể hào hùng, dùng đúng tên cảnh giới (Luyện Khí, Trúc Cơ, Kim Đan...), công pháp và màn bùng nổ.",
    ),
    ReviewStyleSpec(
        "short_drama",
        "Phim ngắn Drama",
        "Mở đầu gây tò mò, cao trào nhanh, giữ chân người xem.",
        "Mở đầu bằng cú sốc trong 3 giây, đẩy nhịp mâu thuẫn dồn dập và giữ kịch tính đến giây cuối.",
    ),
    ReviewStyleSpec(
        "mystery_horror",
        "Trinh thám – Kinh dị",
        "Hồi hộp, bí ẩn, dẫn dắt từng manh mối.",
        "Giọng kể chậm rãi, đầy ám ảnh, thả từng manh mối nhỏ và tạo cảm giác hồi hộp trước khi lật bài.",
    ),
    ReviewStyleSpec(
        "ceo_romance",
        "Tổng tài – Ngôn tình",
        "Lôi cuốn, tập trung vào tình cảm và mâu thuẫn.",
        "Nhấn mạnh màn đối đầu, sủng ngọt, hiểu lầm và khoảnh khắc bảo vệ nhau giữa nam nữ chính.",
    ),
    ReviewStyleSpec(
        "rebirth_revenge",
        "Trọng sinh – Báo thù",
        "Nhấn mạnh thay đổi số phận và những màn đảo ngược.",
        "Làm nổi bật nỗi oan kiếp trước, sự tỉnh táo khi trọng sinh và cảm giác hả hê ở từng màn phản công.",
    ),
    ReviewStyleSpec(
        "action_martial",
        "Hành động – Võ thuật",
        "Nhịp nhanh, mạnh mẽ, mô tả hành động rõ ràng.",
        "Câu ngắn, động từ mạnh, nhịp dồn dập mô tả chính xác đòn thế và không khí nghẹt thở của trận đấu.",
    ),
    ReviewStyleSpec(
        "psychological",
        "Tâm lý – Cảm xúc",
        "Khai thác chiều sâu nội tâm nhân vật.",
        "Đi sâu vào giằng xé nội tâm, bi kịch ẩn sau lựa chọn của nhân vật bằng giọng văn sâu lắng.",
    ),
    ReviewStyleSpec(
        "tiktok_review",
        "Review TikTok",
        "Câu ngắn, nhịp nhanh, mở đầu thu hút.",
        "Mỗi câu tối đa 15–18 chữ, vào thẳng cao trào trong 3 giây đầu, nhịp cực nhanh cho video dọc.",
    ),
    ReviewStyleSpec(
        "youtube_review",
        "Review YouTube",
        "Kể chuyện chi tiết, logic, có phân tích và bình luận.",
        "Trình bày đầy đủ mạch phim logic, có phần bình luận sắc bén và tổng kết giá trị bộ phim.",
    ),
    ReviewStyleSpec(
        "deep_analysis",
        "Phân tích chuyên sâu",
        "Phân tích nhân vật, tình tiết, thông điệp và kết phim.",
        "Mổ xẻ ẩn dụ, chi tiết cài cắm, cấu trúc kịch bản và thông điệp sâu xa của đạo diễn.",
    ),
    ReviewStyleSpec(
        "custom_style",
        "Phong cách cá nhân",
        "Sử dụng Prompt và quy tắc do người dùng tự thiết lập.",
        "Tuân thủ tuyệt đối mẫu Prompt cá nhân do người dùng biên soạn.",
    ),
]


@dataclass
class ReviewVoiceConfig:
    """Cấu hình giọng Review lưu độc lập hoàn toàn với giọng lồng tiếng phim."""

    language: str = "Tiếng Việt"
    provider_id: str = "local_v1"
    voice_id: str = "ngochuyen1-ngoc_huyen"
    voice_name: str = "Ngọc Huyền (Local V1)"
    speed: float = 1.15
    volume_pct: int = 120
    pitch_semitones: float = 0.0
    pause_ms: int = 200
    emotion: str = "tự nhiên"
    normalize_audio: bool = True


@dataclass
class ReviewProConfig:
    """Cấu hình toàn diện của cửa sổ Cấu hình Review Phim nâng cao."""

    # Cột trái: Cách dựng, AI phân tích, Tài khoản, Model, Song song
    build_mode: str = "cumulative_segments"  # fixed_frame | stretch_to_voice | cumulative_segments | smart_cut
    provider_id: str = "gemini"
    model_id: str = "gemini-3.5-flash-lite"
    analysis_method: str = "subtitle"  # video | image | subtitle
    parallel_enabled: bool = True
    chunk_minutes: int = 10
    max_wait_minutes: int = 15
    max_concurrent_tasks: int = 2
    per_account_concurrency: int = 1
    execution_mode: str = "auto"  # sequential | parallel | auto

    # Stretch & Smart Scene settings
    min_stretch_speed: float = 0.85
    max_stretch_speed: float = 1.35
    min_scene_sec: float = 2.0
    max_scene_sec: float = 8.0
    scene_sensitivity: int = 35       # 10..80 (maps to threshold 0.10..0.80)
    face_priority: int = 70           # 0..100
    action_priority: int = 65         # 0..100
    repeat_gap_sec: float = 12.0

    # Cột phải: Giọng Review, Ngôn ngữ, Thể loại, Văn phong, Prompt
    voice: ReviewVoiceConfig = field(default_factory=ReviewVoiceConfig)
    content_genre: str = "Tự động nhận diện"
    speech_language: str = "Tự động nhận diện"
    style_id: str = "demo98_review"
    custom_prompt_id: str = "demo98_default"
    movie_title: str = ""
    channel_name: str = "Demo98 Review"
    episode_label: str = "Tập 1"
    director_notes: str = ""

    # Tùy chỉnh kịch bản nâng cao
    target_duration: str = "3m"       # 30s | 60s | 3m | 5m | 10m | 15m | 20m | auto | custom
    custom_duration_sec: int = 180
    condense_ratio_pct: int = 30
    detail_level: int = 65            # 0..100
    humor_level: int = 60             # 0..100
    drama_level: int = 75             # 0..100
    creativity_level: int = 55        # 0..100
    commentary_freq: int = 50         # 0..100
    words_per_min: int = 175
    hook_seconds: int = 4
    enable_greeting: bool = False
    enable_cta: bool = True
    enable_question: bool = True
    enable_spoiler: bool = False
    keep_orig_quotes: bool = True
    keep_climax_scenes: bool = True
    max_cost_usd: float = 0.0         # 0 = không giới hạn / miễn phí

    # Thanh xuất video cố định phía dưới
    export_fps: int = 60
    motion_smooth: str = "cfr_standard"
    aspect_ratio: str = "original"
    custom_aspect_w: int = 1080
    custom_aspect_h: int = 1920

    def target_duration_seconds(self) -> int:
        mapping = {
            "30s": 30,
            "60s": 60,
            "3m": 180,
            "5m": 300,
            "10m": 600,
            "15m": 900,
            "20m": 1200,
            "auto": 180,
            "custom": max(15, int(self.custom_duration_sec)),
        }
        return mapping.get(self.target_duration, 180)

    def estimate_word_count(self) -> int:
        """Ước tính số từ kịch bản theo thời lượng mục tiêu & tốc độ đọc thực tế của giọng Review."""
        dur_min = self.target_duration_seconds() / 60.0
        eff_wpm = max(80.0, self.words_per_min * max(0.5, min(2.0, self.voice.speed)))
        return max(40, int(round(dur_min * eff_wpm)))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ReviewProConfig":
        if not isinstance(data, dict):
            return cls()
        d = dict(data)
        v_raw = d.pop("voice", None)
        v_cfg = ReviewVoiceConfig(**{k: v for k, v in (v_raw or {}).items() if k in ReviewVoiceConfig.__dataclass_fields__})
        valid = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(voice=v_cfg, **valid)

    def get_style_spec(self) -> ReviewStyleSpec:
        for st in REVIEW_STYLE_LIBRARY:
            if st.id == self.style_id:
                return st
        return REVIEW_STYLE_LIBRARY[0]


@dataclass
class PromptTemplate:
    id: str
    name: str
    content: str
    is_favorite: bool = False
    is_default: bool = False
    updated_at: float = field(default_factory=time.time)

    def render(self, variables: dict[str, str]) -> str:
        out = self.content
        for k, v in variables.items():
            out = out.replace("{" + k.strip("{}") + "}", str(v))
        return out


class PromptTemplateManager:
    """Quản lý thư viện Prompt cá nhân (tạo, sửa, nhân bản, xóa, yêu thích, nhập/xuất JSON, khôi phục mặc định)."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else (Path(__file__).resolve().parent.parent.parent / "data" / "review_prompts")
        self.meta_file = self.data_dir / "templates.json"
        if not self.meta_file.is_file():
            self.reset_defaults()

    @staticmethod
    def default_templates() -> list[PromptTemplate]:
        return [
            PromptTemplate(
                id="demo98_default",
                name="Demo98 Review (Phim ngắn Trung Quốc · Mặc định)",
                content=DEMO98_PRESET_PROMPT,
                is_favorite=True,
                is_default=True,
            ),
            PromptTemplate(
                id="youtube_cinematic",
                name="YouTube Cinematic Storytelling",
                content=(
                    "Viết kịch bản Review phim '{ten_phim}' ({so_tap}, thể loại {the_loai}) cho kênh {ten_kenh} "
                    "bằng {ngon_ngu}, văn phong {van_phong}. Độ dài mục tiêu {thoi_luong} (tốc độ đọc {toc_do_doc}).\n"
                    "Nhân vật chính: {nhan_vat}.\nNội dung gốc: {noi_dung}"
                ),
                is_favorite=False,
                is_default=True,
            ),
            PromptTemplate(
                id="tiktok_fast_hook",
                name="TikTok / Shorts 60s Hook cực nhanh",
                content=(
                    "Viết kịch bản Review cực nhanh cho '{ten_phim}' ({the_loai}) trong {thoi_luong}. "
                    "Mở đầu 3 giây bằng câu hỏi gây sốc, câu ngắn gọn dễ đọc TTS, kết mở kéo bình luận.\n"
                    "Nội dung: {noi_dung}"
                ),
                is_favorite=False,
                is_default=True,
            ),
        ]

    def reset_defaults(self) -> list[PromptTemplate]:
        defs = self.default_templates()
        self._save_all(defs)
        return defs

    def _save_all(self, templates: list[PromptTemplate]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.meta_file.write_text(
            json.dumps([asdict(t) for t in templates], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def list_templates(self) -> list[PromptTemplate]:
        if not self.meta_file.is_file():
            return self.reset_defaults()
        try:
            raw = json.loads(self.meta_file.read_text(encoding="utf-8"))
            return [PromptTemplate(**item) for item in raw]
        except Exception:
            return self.reset_defaults()

    def get_template(self, tpl_id: str) -> PromptTemplate | None:
        return next((t for t in self.list_templates() if t.id == tpl_id), None)

    def save_template(self, tpl: PromptTemplate) -> PromptTemplate:
        items = [t for t in self.list_templates() if t.id != tpl.id]
        tpl.updated_at = time.time()
        items.append(tpl)
        self._save_all(items)
        return tpl

    def duplicate_template(self, tpl_id: str) -> PromptTemplate | None:
        src = self.get_template(tpl_id)
        if src is None:
            return None
        dup = PromptTemplate(
            id=f"custom_{int(time.time() * 1000)}",
            name=f"{src.name} (Bản sao)",
            content=src.content,
            is_favorite=False,
            is_default=False,
        )
        return self.save_template(dup)

    def delete_template(self, tpl_id: str) -> bool:
        items = self.list_templates()
        kept = [t for t in items if t.id != tpl_id]
        if len(kept) == len(items):
            return False
        self._save_all(kept)
        return True

    def toggle_favorite(self, tpl_id: str) -> bool:
        items = self.list_templates()
        state = False
        for t in items:
            if t.id == tpl_id:
                t.is_favorite = not t.is_favorite
                state = t.is_favorite
                break
        self._save_all(items)
        return state

    def export_json(self, out_path: Path) -> Path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps([asdict(t) for t in self.list_templates()], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return out_path

    def import_json(self, in_path: Path) -> int:
        raw = json.loads(Path(in_path).read_text(encoding="utf-8"))
        existing = {t.id: t for t in self.list_templates()}
        added = 0
        for item in raw:
            if isinstance(item, dict) and item.get("id") and item.get("content"):
                existing[str(item["id"])] = PromptTemplate(
                    id=str(item["id"]),
                    name=str(item.get("name", item["id"])),
                    content=str(item["content"]),
                    is_favorite=bool(item.get("is_favorite", False)),
                    is_default=False,
                )
                added += 1
        self._save_all(list(existing.values()))
        return added
