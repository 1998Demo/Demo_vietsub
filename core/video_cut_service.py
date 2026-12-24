from __future__ import annotations

import csv
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.models import Segment
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskCancelledError, TaskControl
from core.video_merger import MergeClipItem, detect_hardware_h264_encoder, probe_video_clip

# ==============================================================================
# 1. CẮT VIDEO — 5 CHẾ ĐỘ (THỦ CÔNG · THỜI LƯỢNG · SỐ PHẦN · MỐC · LOẠI BỎ ĐOẠN)
# ==============================================================================
@dataclass
class CutRange:
    index: int
    start_sec: float
    end_sec: float
    label: str = ""

    @property
    def duration_sec(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)


def parse_hms_to_sec(text: str) -> float:
    parts = [p.strip() for p in (text or "").strip().split(":")]
    if len(parts) == 1:
        return max(0.0, float(parts[0].replace(",", ".")))
    if len(parts) == 2:
        return max(0.0, int(parts[0]) * 60 + float(parts[1].replace(",", ".")))
    if len(parts) == 3:
        return max(0.0, int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2].replace(",", ".")))
    raise ValueError(f"Định dạng thời gian không hợp lệ: {text!r}")


def format_sec_hms(sec: float) -> str:
    s = max(0.0, float(sec))
    whole = int(s)
    h, rem = divmod(whole, 3600)
    m, ss = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{ss:02d}"


def plan_cut_by_duration(total_sec: float, chunk_sec: float) -> list[CutRange]:
    """Chế độ 2: Cắt theo thời lượng cố định (không bao giờ làm mất đoạn cuối!)."""
    tot = max(0.0, float(total_sec))
    step = max(1.0, float(chunk_sec))
    out: list[CutRange] = []
    cur = 0.0
    idx = 1
    while cur < tot - 0.05:
        nxt = min(tot, cur + step)
        out.append(CutRange(index=idx, start_sec=round(cur, 3), end_sec=round(nxt, 3), label=f"Đoạn {idx:03d}"))
        cur = nxt
        idx += 1
    return out


def plan_cut_by_parts(total_sec: float, parts_count: int) -> list[CutRange]:
    """Chế độ 3: Chia đều thành N phần bằng nhau, bảo toàn đúng tổng thời lượng."""
    tot = max(0.0, float(total_sec))
    n = max(1, int(parts_count))
    step = tot / n
    out: list[CutRange] = []
    for i in range(n):
        s = round(i * step, 3)
        e = round(tot if i == n - 1 else (i + 1) * step, 3)
        out.append(CutRange(index=i + 1, start_sec=s, end_sec=e, label=f"Phần {i + 1:03d}"))
    return out


def parse_timestamp_ranges(raw_text: str, total_sec: float = 0.0) -> list[CutRange]:
    """Chế độ 4: Đọc danh sách mốc dạng '00:00:00 - 00:02:30' mỗi dòng."""
    out: list[CutRange] = []
    idx = 1
    for line in (raw_text or "").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = re.split(r"\s*[-–—→]+\s*", s)
        if len(parts) < 2:
            raise ValueError(f"Dòng không đúng định dạng 'bắt đầu - kết thúc': {s}")
        st = parse_hms_to_sec(parts[0])
        en = parse_hms_to_sec(parts[1])
        if total_sec > 0:
            en = min(total_sec, en)
        if en <= st:
            raise ValueError(f"Thời gian kết thúc phải lớn hơn bắt đầu ở dòng: {s}")
        lbl = parts[2].strip() if len(parts) > 2 else f"Mốc {idx:03d}"
        out.append(CutRange(index=idx, start_sec=round(st, 3), end_sec=round(en, 3), label=lbl))
        idx += 1
    return out


def invert_cut_ranges(remove_ranges: list[CutRange], total_sec: float) -> list[CutRange]:
    """Chế độ 5: Loại bỏ các vùng không cần thiết -> trả về các vùng GIỮ LẠI để nối liền."""
    tot = max(0.0, float(total_sec))
    ordered = sorted(
        [(max(0.0, r.start_sec), min(tot, r.end_sec)) for r in remove_ranges if r.end_sec > r.start_sec],
        key=lambda x: x[0],
    )
    kept: list[CutRange] = []
    cursor = 0.0
    idx = 1
    for rs, re_ in ordered:
        if rs > cursor + 0.05:
            kept.append(CutRange(index=idx, start_sec=round(cursor, 3), end_sec=round(rs, 3), label=f"Giữ {idx:03d}"))
            idx += 1
        cursor = max(cursor, re_)
    if tot > cursor + 0.05:
        kept.append(CutRange(index=idx, start_sec=round(cursor, 3), end_sec=round(tot, 3), label=f"Giữ {idx:03d}"))
    return kept


def cut_video_segments_ffmpeg(
    video_path: Path,
    ranges: list[CutRange],
    output_dir: Path,
    *,
    ffmpeg_path: str = "ffmpeg",
    fast_copy: bool = True,
    join_kept_segments: bool = False,
    name_prefix: str = "",
    control: TaskControl | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> list[Path]:
    """
    Cắt video thực tế bằng FFmpeg (dùng chung engine với Video Merger).
    - fast_copy=True: Stream Copy siêu nhanh (cảnh báo lệch nhẹ theo keyframe nếu cắt giữa GOP).
    - fast_copy=False: Frame-accurate H.264/NVENC encode chính xác từng khung hình.
    - join_kept_segments=True: Dùng cho Chế độ 5 (nối các phần giữ lại thành 1 video liền mạch).
    """
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"Không tìm thấy video nguồn: {src}")
    if not ranges:
        raise ValueError("Chưa có đoạn cắt nào hợp lệ.")

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    prefix = (name_prefix or src.stem).strip()
    vcodec, _enc_note = detect_hardware_h264_encoder(ffmpeg_path)
    vinfo = probe_video_clip(src, ffmpeg_path=ffmpeg_path)

    produced: list[Path] = []
    total = len(ranges)

    if join_kept_segments:
        # Chế độ 5: Dùng filter_complex trim/atrim + concat để nối liền các đoạn giữ lại chuẩn PTS
        out_file = out_dir / f"{prefix}_trimmed.mp4"
        f_parts: list[str] = []
        concat_in: list[str] = []
        for i, rng in enumerate(ranges):
            f_parts.append(f"[0:v]trim=start={rng.start_sec:.3f}:end={rng.end_sec:.3f},setpts=PTS-STARTPTS[v{i}]")
            if vinfo.has_audio:
                f_parts.append(f"[0:a]atrim=start={rng.start_sec:.3f}:end={rng.end_sec:.3f},asetpts=PTS-STARTPTS[a{i}]")
                concat_in.append(f"[v{i}][a{i}]")
            else:
                concat_in.append(f"[v{i}]")
        n = len(ranges)
        if vinfo.has_audio:
            f_parts.append(f"{''.join(concat_in)}concat=n={n}:v=1:a=1[outv][outa]")
            maps = ["-map", "[outv]", "-map", "[outa]", "-c:a", "aac", "-b:a", "192k"]
        else:
            f_parts.append(f"{''.join(concat_in)}concat=n={n}:v=1:a=0[outv]")
            maps = ["-map", "[outv]", "-an"]
        cmd = [
            ffmpeg_path, "-y",
            "-i", str(src),
            "-filter_complex", ";".join(f_parts),
            *maps,
            "-c:v", vcodec,
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(out_file),
        ]
        if on_progress:
            on_progress(25, 100, f"Đang loại bỏ đoạn thừa & nối {n} phần giữ lại...")
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
        if proc.returncode != 0 or not out_file.is_file():
            raise RuntimeError(f"FFmpeg nối đoạn giữ lại thất bại: {(proc.stderr or '')[-400:]}")
        if on_progress:
            on_progress(100, 100, f"Hoàn tất xuất {out_file.name}")
        return [out_file]

    for i, rng in enumerate(ranges):
        if control is not None:
            control.check_point()
        out_file = out_dir / f"{prefix}_{rng.index:03d}.mp4"
        dur = max(0.1, rng.end_sec - rng.start_sec)
        if on_progress:
            on_progress(int(i * 100 / max(1, total)), 100, f"Đang cắt {out_file.name} ({format_sec_hms(rng.start_sec)} → {format_sec_hms(rng.end_sec)})...")
        if fast_copy:
            cmd = [
                ffmpeg_path, "-y",
                "-ss", f"{rng.start_sec:.3f}",
                "-i", str(src),
                "-t", f"{dur:.3f}",
                "-c", "copy",
                "-avoid_negative_ts", "make_zero",
                "-movflags", "+faststart",
                str(out_file),
            ]
        else:
            cmd = [
                ffmpeg_path, "-y",
                "-ss", f"{rng.start_sec:.3f}",
                "-i", str(src),
                "-t", f"{dur:.3f}",
                "-c:v", vcodec,
                "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags", "+faststart",
                str(out_file),
            ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
        if proc.returncode != 0 or not out_file.is_file() or out_file.stat().st_size < 1024:
            raise RuntimeError(f"FFmpeg cắt {out_file.name} thất bại: {(proc.stderr or '')[-400:]}")
        produced.append(out_file)

    if on_progress:
        on_progress(100, 100, f"Đã cắt hoàn tất {len(produced)} đoạn video.")
    return produced


# ==============================================================================
# 2. CẮT TẬP NGẮN & SEO (CHIA TẬP THÔNG MINH · 9:16 BLUR-BG · AI SEO + CSV/TXT)
# ==============================================================================
SHORT_VIDEO_PRESETS: dict[str, dict[str, Any]] = {
    "tiktok": {"label": "TikTok (9:16 · 1080×1920)", "ratio": "9:16", "w": 1080, "h": 1920, "target_sec": 60},
    "yt_shorts": {"label": "YouTube Shorts (9:16 · 1080×1920)", "ratio": "9:16", "w": 1080, "h": 1920, "target_sec": 58},
    "fb_reels": {"label": "Facebook Reels (9:16 · 1080×1920)", "ratio": "9:16", "w": 1080, "h": 1920, "target_sec": 60},
    "ig_reels": {"label": "Instagram Reels (9:16 · 1080×1920)", "ratio": "9:16", "w": 1080, "h": 1920, "target_sec": 60},
    "landscape": {"label": "Video ngang (16:9 · 1920×1080)", "ratio": "16:9", "w": 1920, "h": 1080, "target_sec": 180},
    "square": {"label": "Vuông (1:1 · 1080×1080)", "ratio": "1:1", "w": 1080, "h": 1080, "target_sec": 60},
    "portrait_4_5": {"label": "Dọc 4:5 (1080×1350)", "ratio": "4:5", "w": 1080, "h": 1350, "target_sec": 60},
}


@dataclass
class SEOContent:
    main_title: str = ""
    alt_titles: list[str] = field(default_factory=list)
    description: str = ""
    keywords: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    hook_line: str = ""
    thumbnail_text: str = ""
    pinned_comment: str = ""
    cta_line: str = ""


@dataclass
class ShortEpisodePlan:
    episode_num: int
    start_sec: float
    end_sec: float
    title: str = ""
    transcript_excerpt: str = ""
    needs_review: bool = False
    seo: SEOContent = field(default_factory=SEOContent)
    output_video: str = ""
    output_srt: str = ""
    output_thumb: str = ""
    render_status: str = "Chờ render"

    @property
    def duration_sec(self) -> float:
        return max(0.0, self.end_sec - self.start_sec)


def plan_short_episodes(
    total_sec: float,
    *,
    target_sec: float = 60.0,
    min_sec: float = 20.0,
    max_sec: float = 90.0,
    overlap_sec: float = 0.0,
    skip_intro_sec: float = 0.0,
    skip_outro_sec: float = 0.0,
    segments: list[Segment] | None = None,
    series_name: str = "Tap",
) -> list[ShortEpisodePlan]:
    """Chia tập thông minh: ưu tiên cắt đúng điểm kết thúc câu thoại (không cắt ngang câu)."""
    eff_start = max(0.0, float(skip_intro_sec))
    eff_end = max(eff_start + 1.0, float(total_sec) - max(0.0, float(skip_outro_sec)))
    segs = sorted(segments or [], key=lambda s: s.start_ms)

    plans: list[ShortEpisodePlan] = []
    cur = eff_start
    ep = 1
    while cur < eff_end - 0.5:
        ideal_end = min(eff_end, cur + max(1.0, float(target_sec)))
        chosen_end = ideal_end
        needs_rev = False

        if segs and ideal_end < eff_end:
            # Tìm câu thoại kết thúc gần ideal_end nhất trong [cur + min_sec, min(eff_end, cur + max_sec)]
            lo = cur + max(1.0, min_sec)
            hi = min(eff_end, cur + max(target_sec, max_sec))
            candidates = [s.end_ms / 1000.0 for s in segs if lo <= (s.end_ms / 1000.0) <= hi]
            if candidates:
                chosen_end = min(candidates, key=lambda t: abs(t - ideal_end))
            else:
                # Không có ranh giới câu phù hợp -> đánh dấu để người dùng kiểm tra
                needs_rev = True

        # Lấy trích đoạn hội thoại thực tế của tập này (làm đầu vào thật cho SEO)
        ep_lines = [
            (s.translated_text or s.source_text).strip()
            for s in segs
            if (s.start_ms / 1000.0) >= cur - 0.2 and (s.end_ms / 1000.0) <= chosen_end + 0.2
        ]
        excerpt = " ".join(ln for ln in ep_lines if ln)[:420]
        plans.append(
            ShortEpisodePlan(
                episode_num=ep,
                start_sec=round(cur, 3),
                end_sec=round(chosen_end, 3),
                title=f"{series_name} — Tập {ep:03d}",
                transcript_excerpt=excerpt,
                needs_review=needs_rev,
            )
        )
        if chosen_end >= eff_end - 0.1:
            break
        cur = max(cur + 1.0, chosen_end - max(0.0, float(overlap_sec)))
        ep += 1
    return plans


def generate_episode_seo(
    ep: ShortEpisodePlan,
    *,
    series_name: str,
    style: str = "Review phim",
) -> SEOContent:
    """Tạo nội dung SEO bám sát nội dung thực tế của tập (không bịa sai nội dung, không cam kết viral)."""
    excerpt = (ep.transcript_excerpt or "").strip()
    first_sentence = re.split(r"[.!?。\n]+", excerpt)[0].strip() if excerpt else ""
    base_hook = first_sentence[:90] if first_sentence else f"Diễn biến đáng chú ý trong {series_name} Tập {ep.episode_num}"
    clean_tag = re.sub(r"[^0-9A-Za-zÀ-ỹ]+", "", series_name)[:24] or "Demo98VietSub"

    main_title = f"{series_name} Tập {ep.episode_num:03d}: {base_hook}"[:100]
    alt_titles = [
        f"[{style}] {series_name} — Tập {ep.episode_num} ({format_sec_hms(ep.duration_sec)})",
        f"{base_hook} | {series_name} Tập {ep.episode_num}",
        f"{series_name} Phần {ep.episode_num}: Tóm tắt diễn biến chính",
    ]
    desc = (
        f"{main_title}\n"
        f"Thời lượng: {format_sec_hms(ep.duration_sec)} ({format_sec_hms(ep.start_sec)} → {format_sec_hms(ep.end_sec)})\n"
        f"Nội dung trích đoạn: {excerpt or 'Trích đoạn trực tiếp từ video nguồn.'}\n"
        f"Biên tập bằng Demo98 VietSub."
    )
    seo = SEOContent(
        main_title=main_title,
        alt_titles=alt_titles,
        description=desc,
        keywords=[series_name, f"{series_name} tập {ep.episode_num}", style, "vietsub", "tóm tắt phim"],
        hashtags=[f"#{clean_tag}", f"#Tap{ep.episode_num}", "#ReviewPhim", "#VietSub", "#Shorts"],
        hook_line=base_hook,
        thumbnail_text=f"TẬP {ep.episode_num:02d}",
        pinned_comment=f"Bạn nghĩ sao về tình tiết ở Tập {ep.episode_num}? Bình luận bên dưới nhé!",
        cta_line="Nhấn theo dõi để xem tiếp tập kế tiếp.",
    )
    ep.seo = seo
    ep.title = main_title
    return seo


def export_episodes_seo_csv(episodes: list[ShortEpisodePlan], out_csv: Path) -> Path:
    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with out_csv.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["Tap", "BatDau", "KetThuc", "ThoiLuong", "TieuDeChinh", "MoTa", "Hashtags", "CauMoDau", "FileVideo"])
        for ep in episodes:
            w.writerow([
                ep.episode_num,
                format_sec_hms(ep.start_sec),
                format_sec_hms(ep.end_sec),
                format_sec_hms(ep.duration_sec),
                ep.seo.main_title or ep.title,
                ep.seo.description.replace("\n", " | "),
                " ".join(ep.seo.hashtags),
                ep.seo.hook_line,
                ep.output_video,
            ])
    return out_csv


def render_short_episodes_ffmpeg(
    video_path: Path,
    episodes: list[ShortEpisodePlan],
    output_dir: Path,
    *,
    preset_id: str = "tiktok",
    fit_mode: str = "blur_bg",  # "blur_bg" | "crop" | "fit"
    series_name: str = "TenPhim",
    ffmpeg_path: str = "ffmpeg",
    control: TaskControl | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> list[ShortEpisodePlan]:
    """Render hàng loạt tập ngắn chuẩn tỷ lệ 9:16/16:9/1:1/4:5 kèm nền mờ + file SEO TXT + CSV + Thumbnail."""
    src = Path(video_path)
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    preset = SHORT_VIDEO_PRESETS.get(preset_id, SHORT_VIDEO_PRESETS["tiktok"])
    tw, th = int(preset["w"]), int(preset["h"])
    vcodec, _ = detect_hardware_h264_encoder(ffmpeg_path)
    vinfo = probe_video_clip(src, ffmpeg_path=ffmpeg_path)
    safe_series = re.sub(r"[^0-9A-Za-z_\-]+", "_", series_name).strip("_") or src.stem

    for idx, ep in enumerate(episodes):
        if control is not None:
            control.check_point()
        dur = max(0.2, ep.end_sec - ep.start_sec)
        base_name = f"{safe_series}_Tap{ep.episode_num:03d}"
        out_mp4 = out_dir / f"{base_name}.mp4"
        out_txt = out_dir / f"{base_name}_SEO.txt"
        out_thumb = out_dir / f"{base_name}_thumb.jpg"

        if on_progress:
            on_progress(int(idx * 100 / max(1, len(episodes))), 100, f"Đang render {out_mp4.name}...")

        if fit_mode == "crop":
            vf = f"scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},setsar=1"
            filter_args = ["-vf", vf]
        elif fit_mode == "fit":
            vf = f"scale={tw}:{th}:force_original_aspect_ratio=decrease,pad={tw}:{th}:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
            filter_args = ["-vf", vf]
        else:
            # Nền mờ chuyên nghiệp cho TikTok / Shorts / Reels (9:16)
            fc = (
                f"[0:v]split=2[bg][fg];"
                f"[bg]scale={tw}:{th}:force_original_aspect_ratio=increase,crop={tw}:{th},boxblur=18:4[bgb];"
                f"[fg]scale={tw}:{th}:force_original_aspect_ratio=decrease[fgb];"
                f"[bgb][fgb]overlay=(W-w)/2:(H-h)/2,setsar=1[outv]"
            )
            filter_args = ["-filter_complex", fc, "-map", "[outv]"]
            if vinfo.has_audio:
                filter_args.extend(["-map", "0:a?"])

        cmd = [
            ffmpeg_path, "-y",
            "-ss", f"{ep.start_sec:.3f}",
            "-i", str(src),
            "-t", f"{dur:.3f}",
            *filter_args,
            "-c:v", vcodec,
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            str(out_mp4),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
        if proc.returncode != 0 or not out_mp4.is_file():
            ep.render_status = "Lỗi render"
            raise RuntimeError(f"Render {out_mp4.name} thất bại: {(proc.stderr or '')[-400:]}")

        # Trích xuất thumbnail đại diện tại giữa tập
        mid_t = ep.start_sec + dur * 0.4
        subprocess.run(
            [ffmpeg_path, "-y", "-ss", f"{mid_t:.3f}", "-i", str(src), "-vframes", "1", "-q:v", "3", str(out_thumb)],
            capture_output=True,
            check=False,
            **no_window_kwargs(),
        )
        # Xuất file SEO TXT đi kèm
        seo_txt = (
            f"TIÊU ĐỀ CHÍNH:\n{ep.seo.main_title or ep.title}\n\n"
            f"TIÊU ĐỀ THAY THẾ:\n" + "\n".join(f"- {t}" for t in ep.seo.alt_titles) + "\n\n"
            f"MÔ TẢ:\n{ep.seo.description}\n\n"
            f"HASHTAG:\n{' '.join(ep.seo.hashtags)}\n\n"
            f"CÂU MỞ ĐẦU:\n{ep.seo.hook_line}\n\n"
            f"BÌNH LUẬN GHIM:\n{ep.seo.pinned_comment}\n"
        )
        out_txt.write_text(seo_txt, encoding="utf-8")
        ep.output_video = str(out_mp4)
        ep.output_thumb = str(out_thumb) if out_thumb.is_file() else ""
        ep.render_status = "Hoàn thành"

    export_episodes_seo_csv(episodes, out_dir / f"{safe_series}_SEO_List.csv")
    if on_progress:
        on_progress(100, 100, f"Hoàn tất tạo {len(episodes)} tập ngắn + SEO CSV/TXT.")
    return episodes


# ==============================================================================
# 3. PHÂN TÍCH TẬP TRÙNG & TẬP THIẾU CHO GHÉP VIDEO DÀI (SẮP XẾP SỐ TỰ NHIÊN)
# ==============================================================================
_EP_NUM_RE = re.compile(r"(?:tap|tập|ep|episode|e|part|p)?[\s_\-]*(\d+)", re.IGNORECASE)


def natural_episode_sort_key(path: Path) -> list[Any]:
    """Sắp xếp số tự nhiên chuẩn: Tập 1, Tập 2, ..., Tập 10, Tập 11."""
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r"(\d+)", path.name)]


def detect_duplicate_and_missing_episodes(paths: list[Path]) -> dict[str, Any]:
    """Phát hiện file trùng lặp và số tập bị thiếu trong chuỗi (VD: có Tập 1, 2, 4 -> thiếu Tập 3)."""
    seen_names: set[str] = set()
    duplicates: list[str] = []
    nums: list[int] = []
    for p in paths:
        key = p.name.lower()
        if key in seen_names:
            duplicates.append(p.name)
        seen_names.add(key)
        matches = re.findall(r"\d+", p.stem)
        if matches:
            nums.append(int(matches[-1]))

    missing: list[int] = []
    if len(nums) >= 2:
        lo, hi = min(nums), max(nums)
        if hi - lo <= 500:
            present = set(nums)
            missing = [n for n in range(lo, hi + 1) if n not in present]
    return {"duplicates": duplicates, "missing_episodes": missing}
