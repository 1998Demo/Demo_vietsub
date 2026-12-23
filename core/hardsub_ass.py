from __future__ import annotations

import textwrap
from dataclasses import dataclass
from pathlib import Path

from core.models import Segment


@dataclass
class HardSubStyle:
    """Cấu hình hiển thị phụ đề HardSub (libass) chuẩn Unicode tiếng Việt."""

    font_name: str = "Be Vietnam Pro SemiBold"
    font_size: int = 44
    text_color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_width: float = 2.6
    shadow_depth: float = 1.6
    bg_box_enabled: bool = False
    bg_color: str = "#000000"
    bg_opacity_pct: int = 55
    position: str = "bottom"  # bottom | middle | top
    margin_bottom_pct: float = 8.0
    line_spacing: int = 4
    fade_ms: int = 90
    max_lines: int = 2
    bold: bool = True


@dataclass
class HardSubExportConfig:
    """Đầy đủ 8 tùy chọn xuất phụ đề cho module Lồng tiếng & Dịch thuật."""

    show_translated_on_video: bool = True
    export_vi_hardsub: bool = True
    show_original_sub: bool = False
    show_bilingual_sub: bool = False
    export_srt: bool = False
    export_ass: bool = False
    embed_softsub: bool = False
    export_no_sub: bool = False


def _hex_to_ass_color(hex_color: str, alpha_pct: int = 0) -> str:
    """Chuyển #RRGGBB + độ trong suốt (0=đục, 100=trong suốt) sang &HAABBGGRR của ASS."""
    h = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "FFFFFF"
    rr, gg, bb = h[0:2], h[2:4], h[4:6]
    aa = max(0, min(255, int(round((alpha_pct / 100.0) * 255))))
    return f"&H{aa:02X}{bb.upper()}{gg.upper()}{rr.upper()}"


def _ms_to_ass_time(ms: int) -> str:
    ms = max(0, int(ms))
    cs = (ms % 1000) // 10
    s = (ms // 1000) % 60
    m = (ms // 60000) % 60
    h = ms // 3600000
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_text(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\r", "").strip()


def _wrap_vietnamese_lines(text: str, video_w: int, video_h: int, max_lines: int = 2) -> str:
    """Tự động xuống dòng tiếng Việt hợp lý cho cả video ngang 16:9 và dọc 9:16, không vượt khung hình."""
    clean = " ".join(_escape_ass_text(text).split())
    if not clean:
        return ""
    is_portrait = video_h > video_w
    max_chars = 26 if is_portrait else 44
    if len(clean) <= max_chars:
        return clean
    lines = textwrap.wrap(clean, width=max_chars, break_long_words=False, break_on_hyphens=False)
    if len(lines) > max_lines:
        # Gộp gọn phần dư vào dòng cuối để không mất nội dung quan trọng
        head = lines[: max_lines - 1]
        tail = " ".join(lines[max_lines - 1 :])
        lines = head + [tail]
    return "\\N".join(lines)


def generate_ass_file(
    segments: list[Segment],
    out_ass: Path,
    video_width: int = 1920,
    video_height: int = 1080,
    style: HardSubStyle | None = None,
    mode: str = "vi",  # "vi" | "orig" | "bilingual"
) -> Path:
    """Sinh file ASS chuẩn UTF-8 cho libass (đầy đủ dấu tiếng Việt, tự scale theo ngang/dọc)."""
    st = style or HardSubStyle()
    vw = max(320, int(video_width or 1920))
    vh = max(240, int(video_height or 1080))
    is_portrait = vh > vw

    # Tự điều chỉnh cỡ chữ tỷ lệ theo chiều cao khung hình để Preview & Render đồng nhất
    base_fs = int(round(st.font_size * (vh / 1080.0)))
    if is_portrait:
        base_fs = int(round(base_fs * 0.86))
    font_px = max(18, min(92, base_fs))
    orig_px = max(14, int(round(font_px * 0.72)))

    align_map = {"bottom": 2, "middle": 5, "top": 8}
    alignment = align_map.get(st.position, 2)
    margin_v = max(16, int(round(vh * (st.margin_bottom_pct / 100.0))))
    margin_lr = max(24, int(round(vw * (0.06 if is_portrait else 0.05))))

    primary_col = _hex_to_ass_color(st.text_color, 0)
    outline_col = _hex_to_ass_color(st.outline_color, 0)
    back_alpha = (100 - st.bg_opacity_pct) if st.bg_box_enabled else 45
    back_col = _hex_to_ass_color(st.bg_color, back_alpha)
    border_style = 3 if st.bg_box_enabled else 1
    bold_flag = -1 if st.bold else 0

    header = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {vw}",
        f"PlayResY: {vh}",
        "WrapStyle: 2",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Default,{st.font_name},{font_px},{primary_col},&H000000FF,{outline_col},{back_col},"
        f"{bold_flag},0,0,0,100,100,0,0,{border_style},{st.outline_width:.1f},{st.shadow_depth:.1f},"
        f"{alignment},{margin_lr},{margin_lr},{margin_v},1",
        f"Style: OrigSub,{st.font_name},{orig_px},&H00D4D4D8,&H000000FF,{outline_col},{back_col},"
        f"0,0,0,0,100,100,0,0,{border_style},{max(1.4, st.outline_width - 0.6):.1f},{st.shadow_depth:.1f},"
        f"{alignment},{margin_lr},{margin_lr},{margin_v + font_px + st.line_spacing + 8},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    fade_tag = f"{{\\fad({st.fade_ms},{st.fade_ms})}}" if st.fade_ms > 0 else ""
    events: list[str] = []
    for seg in segments:
        start_s = _ms_to_ass_time(seg.start_ms)
        end_s = _ms_to_ass_time(max(seg.start_ms + 120, seg.end_ms))
        vi_txt = _wrap_vietnamese_lines(seg.translated_text or "", vw, vh, max_lines=st.max_lines)
        orig_txt = _wrap_vietnamese_lines(seg.source_text or "", vw, vh, max_lines=st.max_lines)

        if mode == "orig":
            if orig_txt:
                events.append(f"Dialogue: 0,{start_s},{end_s},Default,,0,0,0,,{fade_tag}{orig_txt}")
        elif mode == "bilingual":
            if orig_txt:
                events.append(f"Dialogue: 0,{start_s},{end_s},OrigSub,,0,0,0,,{fade_tag}{orig_txt}")
            if vi_txt:
                events.append(f"Dialogue: 1,{start_s},{end_s},Default,,0,0,0,,{fade_tag}{vi_txt}")
        else:
            # Mặc định: ưu tiên bản dịch tiếng Việt
            txt = vi_txt or orig_txt
            if txt:
                events.append(f"Dialogue: 0,{start_s},{end_s},Default,,0,0,0,,{fade_tag}{txt}")

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    # Ghi UTF-8 with BOM để libass trên Windows nhận diện tiếng Việt 100% không lỗi font
    out_ass.write_text("\n".join(header + events) + "\n", encoding="utf-8-sig")
    return out_ass


def escape_ffmpeg_ass_filter_path(ass_path: Path) -> str:
    """Escape đường dẫn Windows chuẩn cho filter `ass=` của FFmpeg/libass."""
    p = ass_path.resolve().as_posix()
    p = p.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    return p
