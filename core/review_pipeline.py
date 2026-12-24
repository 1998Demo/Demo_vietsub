from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.subprocess_utils import no_window_kwargs
from core.models import Segment, SubtitleDocument, TranslateContext
from core.subtitle_io import export_subtitle, ms_to_srt_time
from core.task_queue import TaskControl
from providers.translate.base import TranslateProvider

REVIEW_STYLES: list[tuple[str, str]] = [
    ("youtube_hook", "Cuốn hút YouTube / TikTok (Hook 3s + diễn biến + twist)"),
    ("funny", "Hài hước, cà khịa duyên dáng"),
    ("deep_analysis", "Phân tích sâu tâm lý & chi tiết ẩn"),
    ("shorts_fast", "Ngắn gọn tốc độ cao (Shorts / Reels 60–90s)"),
]


@dataclass
class ReviewRenderOptions:
    """Cấu hình xuất Video Review Phim AI (tỷ lệ, độ phân giải, FPS, tốc độ, che sub, watermark, nhạc nền)."""

    aspect_ratio: str = "original"  # "original" | "16:9" | "9:16" | "1:1"
    resolution: str = "1080p"  # "original" | "1080p" | "720p" | "480p"
    fps: int = 60  # 0 = gốc, 24, 30, 60
    video_speed: float = 1.0
    voice_speed_pct: int = 120
    voice_muted: bool = False
    orig_audio_pct: int = 20
    orig_audio_muted: bool = False
    auto_ducking: bool = False
    ducking_reduction_pct: int = 70
    ducking_attack_ms: int = 150
    ducking_release_ms: int = 500
    flip_horizontal: bool = False
    flip_vertical: bool = False
    che_sub_enabled: bool = False
    filter_vivid: bool = False
    burn_subtitle: bool = False
    overlay_text: str = ""
    watermark_text: str = ""
    chunk_minutes: int = 10
    bgm_path: Path | None = None
    bgm_volume: float = 0.30


def build_video_filter_chain(options: ReviewRenderOptions) -> list[str]:
    """Dựng chuỗi bộ lọc FFmpeg (-vf) từ ReviewRenderOptions."""
    vf: list[str] = []
    if abs(options.video_speed - 1.0) >= 0.01:
        pts = 1.0 / max(0.5, min(2.0, options.video_speed))
        vf.append(f"setpts={pts:.4f}*PTS")
    if options.flip_horizontal:
        vf.append("hflip")
    if options.flip_vertical:
        vf.append("vflip")
    if options.filter_vivid:
        vf.append("eq=contrast=1.06:saturation=1.12")
    if options.che_sub_enabled:
        # Làm mờ nhẹ vùng dải phụ đề cứng ở 14% cuối khung hình
        vf.append("drawbox=x=0:y=ih*0.86:w=iw:h=ih*0.14:color=black@0.65:t=fill")

    # Tỷ lệ & độ phân giải đích
    target_h = {"1080p": 1080, "720p": 720, "480p": 480}.get(options.resolution, 0)
    if options.aspect_ratio == "16:9":
        h = target_h or 1080
        w = int(round(h * 16 / 9))
        vf.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
    elif options.aspect_ratio == "9:16":
        w = target_h or 1080
        h = int(round(w * 16 / 9))
        vf.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2")
    elif options.aspect_ratio == "1:1":
        s = target_h or 1080
        vf.append(f"scale={s}:{s}:force_original_aspect_ratio=decrease,pad={s}:{s}:(ow-iw)/2:(oh-ih)/2")
    elif target_h > 0:
        vf.append(f"scale=-2:{target_h}")

    return vf


@dataclass
class ReviewScene:
    index: int
    start_ms: int
    end_ms: int
    beat_title: str
    narration: str


@dataclass
class ReviewScript:
    title: str
    hook: str
    style: str
    scenes: list[ReviewScene] = field(default_factory=list)

    def to_segments(self) -> list[Segment]:
        """Chuyển kịch bản Review thành danh sách Segment để đẩy thẳng sang Lồng tiếng TTS."""
        out: list[Segment] = []
        cursor_ms = 0
        idx = 1
        if self.hook.strip():
            dur = max(2500, int(len(self.hook.strip()) * 65))
            out.append(
                Segment(
                    index=idx,
                    start_ms=cursor_ms,
                    end_ms=cursor_ms + dur,
                    speaker_id="ReviewMC",
                    source_text=self.hook.strip(),
                    translated_text=self.hook.strip(),
                )
            )
            cursor_ms += dur + 250
            idx += 1

        for sc in self.scenes:
            text = sc.narration.strip()
            if not text:
                continue
            dur = max(2500, int(len(text) * 65))
            out.append(
                Segment(
                    index=idx,
                    start_ms=cursor_ms,
                    end_ms=cursor_ms + dur,
                    speaker_id="ReviewMC",
                    source_text=text,
                    translated_text=text,
                    ass_meta={
                        "review_video_start_ms": str(sc.start_ms),
                        "review_video_end_ms": str(sc.end_ms),
                        "review_beat": sc.beat_title,
                    },
                )
            )
            cursor_ms += dur + 250
            idx += 1
        return out

    def to_plain_text(self) -> str:
        lines = [f"TIÊU ĐỀ: {self.title}", f"HOOK 3 GIÂY: {self.hook}", ""]
        for sc in self.scenes:
            lines.append(
                f"[{sc.index}] ({ms_to_srt_time(sc.start_ms)} -> {ms_to_srt_time(sc.end_ms)}) {sc.beat_title}"
            )
            lines.append(sc.narration.strip())
            lines.append("")
        return "\n".join(lines).strip() + "\n"


def _extract_json_object(raw: str) -> dict[str, Any]:
    cleaned = raw.strip()
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, flags=re.IGNORECASE)
    if m:
        cleaned = m.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("Phản hồi AI không phải JSON object hợp lệ.")
    return data


class ReviewPhimPipeline:
    """Pipeline tạo kịch bản Review Phim AI từ phụ đề & cắt ghép video review bằng FFmpeg."""

    def __init__(self, audio_engine: AudioEngine) -> None:
        self.audio_engine = audio_engine

    @staticmethod
    def _build_review_prompt(
        segments: list[Segment],
        style_label: str,
        target_minutes: int,
        movie_title: str,
        user_notes: str,
    ) -> str:
        # Nén transcript có mốc thời gian để vừa context window của cả model 3B–7B lẫn cloud LLM
        transcript_lines: list[str] = []
        for s in segments[:250]:
            text = (s.translated_text or s.source_text).strip().replace("\n", " ")
            if text:
                transcript_lines.append(f"[{s.start_ms}-{s.end_ms}] ({s.speaker_id}) {text}")
        transcript_block = "\n".join(transcript_lines)
        scene_count = max(4, min(14, target_minutes * 3))

        # Áp dụng Prompt riêng của 21 phong cách Review (bao gồm Demo98 Review)
        style_directive = ""
        try:
            from core.review_studio.models import REVIEW_STYLE_LIBRARY

            for sp in REVIEW_STYLE_LIBRARY:
                if sp.id == style_label or sp.name == style_label:
                    style_directive = f"\n- Chỉ dẫn văn phong chuyên biệt: {sp.prompt_directive}"
                    break
        except Exception:
            pass

        return (
            "Bạn là biên kịch Review Phim tiếng Việt chuyên nghiệp (phong cách kênh review triệu view).\n"
            f"- Tên phim / tập: {movie_title or 'Chưa đặt tên'}\n"
            f"- Phong cách: {style_label}{style_directive}\n"
            f"- Thời lượng đọc mục tiêu: khoảng {target_minutes} phút (~{scene_count} phân cảnh)\n"
            f"- Ghi chú thêm: {user_notes or 'Không có'}\n\n"
            "Hãy đọc lời thoại có mốc thời gian [start_ms-end_ms] dưới đây và viết kịch bản Review Phim tiếng Việt tự nhiên, "
            "giàu nhịp điệu kể chuyện (không liệt kê khô khan).\n"
            "BẮT BUỘC trả về DUY NHẤT một JSON object theo đúng cấu trúc:\n"
            '{"title": "Tiêu đề hấp dẫn", "hook": "Câu mở đầu gây tò mò trong 3 giây đầu", '
            '"scenes": [{"start_ms": 0, "end_ms": 15000, "beat_title": "Mở màn", "narration": "Lời dẫn tiếng Việt..."}]}\n\n'
            "LỜI THOẠI PHIM:\n"
            + transcript_block
        )

    def _call_llm_raw(self, provider: TranslateProvider, prompt: str, model: str) -> str:
        """Gọi trực tiếp provider LLM có sẵn bằng giao diện translate 1-line hoặc API nội bộ."""
        # Tái sử dụng trực tiếp provider.translate với 1 segment đặc biệt yêu cầu JSON,
        # hoặc gọi nhánh chuyên dụng nếu là OpenAI-compat / Gemini / Anthropic / Ollama.
        pid = provider.provider_id
        if pid in ("mock_translate", "google_translate"):
            return ""

        if hasattr(provider, "call_raw"):
            return str(provider.call_raw(prompt, model=model) or "")

        seg = Segment(index=1, start_ms=0, end_ms=1000, source_text=prompt)
        ctx = TranslateContext(model=model, source_lang="auto", target_lang="vi")
        out = provider.translate([seg], ctx, [])
        return out[0] if out else ""

    @staticmethod
    def _fallback_script(
        segments: list[Segment],
        style: str,
        target_minutes: int,
        movie_title: str,
    ) -> ReviewScript:
        """Tạo kịch bản khung nhanh từ phụ đề khi người dùng chưa cấu hình API key LLM."""
        non_empty = [s for s in segments if (s.translated_text or s.source_text).strip()]
        scene_count = max(3, min(8, target_minutes * 2))
        chunk_size = max(1, len(non_empty) // scene_count) if non_empty else 1
        scenes: list[ReviewScene] = []
        idx = 1
        for i in range(0, len(non_empty), chunk_size):
            chunk = non_empty[i : i + chunk_size]
            if not chunk:
                continue
            sample_lines = " ".join((s.translated_text or s.source_text).strip() for s in chunk[:3])
            scenes.append(
                ReviewScene(
                    index=idx,
                    start_ms=chunk[0].start_ms,
                    end_ms=chunk[-1].end_ms,
                    beat_title=f"Diễn biến {idx}",
                    narration=f"Ở phân đoạn này, câu chuyện tiếp nối với chi tiết: {sample_lines}",
                )
            )
            idx += 1
        title = f"Review {movie_title or 'Phim'} — Tóm tắt nhanh các tình tiết nổi bật"
        hook = (
            f"Bạn sẽ không ngờ chuyện gì xảy ra ngay ở những phút đầu của {movie_title or 'tập phim này'}! "
            "Cùng mình điểm nhanh toàn bộ diễn biến nhé."
        )
        return ReviewScript(title=title, hook=hook, style=style, scenes=scenes)

    @staticmethod
    def _validate_and_normalize_scenes(scenes: list[ReviewScene], max_duration_ms: int) -> list[ReviewScene]:
        """Kiểm định kịch bản AI: không segment rỗng, 0 <= start < end <= duration, không chồng lấn ngoài chủ đích."""
        cleaned: list[ReviewScene] = []
        cap_ms = max(1000, int(max_duration_ms)) if max_duration_ms > 0 else 0
        prev_end = 0
        for sc in scenes:
            nar = (sc.narration or "").strip()
            if not nar:
                continue
            s_ms = max(prev_end, max(0, int(sc.start_ms)))
            e_ms = max(s_ms + 500, int(sc.end_ms))
            if cap_ms > 0:
                if s_ms >= cap_ms:
                    s_ms = max(0, cap_ms - 1000)
                e_ms = min(cap_ms, max(s_ms + 400, e_ms))
            cleaned.append(
                ReviewScene(
                    index=len(cleaned) + 1,
                    start_ms=s_ms,
                    end_ms=e_ms,
                    beat_title=(sc.beat_title or f"Phân cảnh {len(cleaned) + 1}").strip(),
                    narration=nar,
                )
            )
            prev_end = e_ms
        return cleaned

    def generate_review_script_from_sources(
        self,
        provider: TranslateProvider,
        *,
        source_subtitles: list[Segment] | None = None,
        source_transcript: list[Segment] | None = None,
        visual_segments: list[Any] | None = None,
        duration_sec: float = 0.0,
        style: str = "youtube_hook",
        target_minutes: int = 3,
        model: str = "",
        movie_title: str = "",
        user_notes: str = "",
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> ReviewScript:
        """
        Tạo kịch bản Review Phim AI ĐỘC LẬP từ bất kỳ nguồn nội dung thực tế nào:
        - Phụ đề chỉ định (source_subtitles) nếu có
        - Lời thoại nhận diện từ âm thanh (source_transcript) nếu có
        - Phân cảnh & hình ảnh video (visual_segments) nếu không có phụ đề/lời thoại
        KHÔNG yêu cầu file SRT hay dự án có sẵn.
        """
        if control:
            control.check_point()

        # Tổng hợp danh sách segment nội bộ từ nguồn có sẵn (ưu tiên SRT chỉ định -> Transcript -> Visual Scenes)
        combined: list[Segment] = []
        if source_subtitles:
            combined = list(source_subtitles)
        elif source_transcript:
            combined = list(source_transcript)
        elif visual_segments:
            for idx, vs in enumerate(visual_segments, start=1):
                combined.append(
                    Segment(
                        index=idx,
                        start_ms=max(0, int(getattr(vs, "start_ms", 0))),
                        end_ms=max(500, int(getattr(vs, "end_ms", 5000))),
                        source_text=str(getattr(vs, "scene_description", "") or f"Phân cảnh {idx}"),
                    )
                )

        if not combined:
            raise ValueError(
                "Không có nguồn dữ liệu thực tế nào từ video (không có phụ đề, không có lời thoại và không trích được phân cảnh hình ảnh)."
            )

        max_dur_ms = int(round(duration_sec * 1000)) if duration_sec > 0 else max(s.end_ms for s in combined)
        script = self.generate_review_script(
            provider=provider,
            segments=combined,
            style=style,
            target_minutes=target_minutes,
            model=model,
            movie_title=movie_title,
            user_notes=user_notes,
            control=control,
            on_progress=on_progress,
        )
        script.scenes = self._validate_and_normalize_scenes(script.scenes, max_dur_ms)
        return script

    def generate_review_script(
        self,
        provider: TranslateProvider,
        segments: list[Segment],
        style: str = "youtube_hook",
        target_minutes: int = 3,
        model: str = "",
        movie_title: str = "",
        user_notes: str = "",
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> ReviewScript:
        if not segments:
            raise ValueError("Không có dữ liệu nội dung video (phụ đề, lời thoại hoặc phân cảnh) để tạo kịch bản Review AI.")
        if control:
            control.check_point()

        style_label = dict(REVIEW_STYLES).get(style, style)
        if on_progress:
            on_progress(15, 100, f"Đang phân tích {len(segments)} dòng thoại để lên khung Review...")

        if provider.provider_id in ("mock_translate", "google_translate"):
            script = self._fallback_script(segments, style, target_minutes, movie_title)
            if on_progress:
                on_progress(100, 100, f"Đã tạo khung Review nhanh ({len(script.scenes)} phân cảnh). Chọn Gemini/OpenAI/Ollama để AI viết sâu hơn.")
            return script

        prompt = self._build_review_prompt(segments, style_label, target_minutes, movie_title, user_notes)
        if on_progress:
            on_progress(40, 100, f"Đang gửi kịch bản tới {provider.spec.name} ({model or 'mặc định'})...")

        raw = self._call_llm_raw(provider, prompt, model)
        if control:
            control.check_point()
        if on_progress:
            on_progress(85, 100, "Đang dựng cấu trúc phân cảnh & mốc thời gian...")

        try:
            data = _extract_json_object(raw)
            scenes: list[ReviewScene] = []
            for idx, item in enumerate(data.get("scenes") or [], start=1):
                scenes.append(
                    ReviewScene(
                        index=idx,
                        start_ms=max(0, int(item.get("start_ms", 0))),
                        end_ms=max(0, int(item.get("end_ms", 0))),
                        beat_title=str(item.get("beat_title") or f"Cảnh {idx}"),
                        narration=str(item.get("narration") or "").strip(),
                    )
                )
            if not scenes:
                raise ValueError("AI không trả về phân cảnh nào.")
            script = ReviewScript(
                title=str(data.get("title") or f"Review {movie_title or 'Phim'}"),
                hook=str(data.get("hook") or ""),
                style=style,
                scenes=scenes,
            )
        except Exception:
            # Nếu LLM trả văn bản tự do thay vì JSON, vẫn gói gọn thành cảnh đầu để người dùng không mất nội dung
            script = ReviewScript(
                title=f"Review {movie_title or 'Phim'}",
                hook="",
                style=style,
                scenes=[
                    ReviewScene(
                        index=1,
                        start_ms=segments[0].start_ms,
                        end_ms=segments[-1].end_ms,
                        beat_title="Kịch bản Review AI",
                        narration=raw.strip(),
                    )
                ],
            )

        if on_progress:
            on_progress(100, 100, f"Hoàn tất kịch bản Review Phim AI ({len(script.scenes)} phân cảnh).")
        return script

    @staticmethod
    def export_script_txt(script: ReviewScript, out_path: Path) -> Path:
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(script.to_plain_text(), encoding="utf-8")
        return p

    @staticmethod
    def export_script_srt(script: ReviewScript, out_path: Path) -> Path:
        doc = SubtitleDocument(format="srt", source_path="", segments=script.to_segments())
        return export_subtitle(doc, out_path, use_translated=True)

    def extract_thumbnail(self, video_path: Path, output_jpg: Path, at_seconds: float = 3.0) -> Path:
        """Trích xuất ảnh Thumbnail từ video bằng FFmpeg."""
        ffmpeg_bin = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg_bin:
            raise RuntimeError("Không tìm thấy FFmpeg để chụp Thumbnail.")
        out_p = Path(output_jpg)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-ss",
                f"{max(0.0, at_seconds):.2f}",
                "-i",
                str(video_path),
                "-frames:v",
                "1",
                "-q:v",
                "2",
                str(out_p),
            ],
            capture_output=True,
            text=True,
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not out_p.exists():
            raise RuntimeError(f"Không thể tạo Thumbnail: {proc.stderr.strip()}")
        return out_p

    def render_review_video(
        self,
        video_path: Path,
        script: ReviewScript,
        output_mp4: Path,
        bgm_path: Path | None = None,
        bgm_volume: float = 0.30,
        render_options: ReviewRenderOptions | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        """Cắt ghép các đoạn cảnh tiêu biểu từ video gốc theo mốc thời gian ReviewScene thành file MP4.

        Áp dụng đầy đủ bộ lọc ReviewRenderOptions (tỷ lệ, 1080p/720p, FPS, tốc độ, lật, che sub)
        và trộn nhạc nền bổ sung nếu có.
        """
        opts = render_options or ReviewRenderOptions(bgm_path=bgm_path, bgm_volume=bgm_volume)
        if bgm_path is not None:
            opts.bgm_path = bgm_path
            opts.bgm_volume = bgm_volume

        ffmpeg_bin = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg_bin:
            raise RuntimeError("Không tìm thấy FFmpeg để cắt ghép video review.")
        vid = Path(video_path)
        if not vid.is_file():
            raise FileNotFoundError(f"Không tìm thấy tệp video gốc: {vid}")

        out_p = Path(output_mp4)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        tmp_dir = out_p.parent / f"_review_clips_{out_p.stem}"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        clip_files: list[Path] = []
        vf_chain = build_video_filter_chain(opts)

        try:
            total = max(1, len(script.scenes))
            for i, sc in enumerate(script.scenes, start=1):
                if control:
                    control.check_point()
                start_sec = max(0.0, sc.start_ms / 1000.0)
                dur_sec = max(2.0, min(15.0, (sc.end_ms - sc.start_ms) / 1000.0 if sc.end_ms > sc.start_ms else 4.0))
                clip_out = tmp_dir / f"clip_{i:03d}.mp4"
                if on_progress:
                    on_progress(int((i - 1) / total * 75), 100, f"Đang cắt cảnh {i}/{total}: {sc.beat_title}...")
                cmd = [
                    ffmpeg_bin,
                    "-y",
                    "-ss",
                    f"{start_sec:.3f}",
                    "-i",
                    str(vid),
                    "-t",
                    f"{dur_sec:.3f}",
                ]
                if vf_chain:
                    cmd.extend(["-vf", ",".join(vf_chain)])
                if opts.fps > 0:
                    cmd.extend(["-r", str(opts.fps)])
                # Áp dụng mức âm thanh gốc thực tế (0–200% hoặc tắt tiếng) kèm Limiter chống vỡ tiếng
                orig_gain = 0.0 if opts.orig_audio_muted else max(0.0, min(2.0, opts.orig_audio_pct / 100.0))
                if orig_gain <= 0.001:
                    cmd.extend(["-af", "volume=0.0"])
                elif abs(orig_gain - 1.0) >= 0.01:
                    cmd.extend(["-af", f"volume={orig_gain:.2f},alimiter=limit=0.95"])
                cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", str(clip_out)])
                proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
                if proc.returncode == 0 and clip_out.exists():
                    clip_files.append(clip_out)

            if not clip_files:
                raise RuntimeError("Không cắt được cảnh nào từ video gốc.")

            if on_progress:
                on_progress(82, 100, "Đang ghép các cảnh thành video Review...")
            concat_list = tmp_dir / "concat.txt"
            concat_list.write_text(
                "\n".join(f"file '{c.resolve().as_posix()}'" for c in clip_files),
                encoding="utf-8",
            )
            has_bgm = bool(opts.bgm_path and Path(opts.bgm_path).is_file())
            merged_raw = tmp_dir / "merged_no_bgm.mp4" if has_bgm else out_p
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_list),
                    "-c",
                    "copy",
                    str(merged_raw),
                ],
                capture_output=True,
                text=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode != 0 or not merged_raw.exists():
                raise RuntimeError(f"Ghép video review thất bại: {proc.stderr.strip()}")

            if has_bgm and opts.bgm_path:
                if on_progress:
                    on_progress(90, 100, f"Đang trộn nhạc nền ({int(round(opts.bgm_volume * 100))}%)...")
                vol = max(0.0, min(1.0, float(opts.bgm_volume)))
                mix_proc = subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-i",
                        str(merged_raw),
                        "-stream_loop",
                        "-1",
                        "-i",
                        str(opts.bgm_path),
                        "-filter_complex",
                        f"[1:a]volume={vol:.2f}[bgm];[0:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                        "-map",
                        "0:v:0",
                        "-map",
                        "[aout]",
                        "-c:v",
                        "copy",
                        "-c:a",
                        "aac",
                        "-shortest",
                        str(out_p),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                    **no_window_kwargs(),
                )
                if mix_proc.returncode != 0 or not out_p.exists():
                    raise RuntimeError(f"Trộn nhạc nền thất bại: {mix_proc.stderr.strip()}")

            if on_progress:
                on_progress(100, 100, f"Đã xuất video Review tại {out_p.name}.")
            return out_p
        finally:
            import shutil

            shutil.rmtree(tmp_dir, ignore_errors=True)
