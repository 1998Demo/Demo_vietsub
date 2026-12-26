from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.subprocess_utils import no_window_kwargs


@dataclass
class ExportPreset:
    id: str
    name: str
    description: str
    container: str = "mp4"
    video_codec: str = "h264"  # h264 | hevc | copy
    crf: int = 18
    audio_codec: str = "aac"
    audio_bitrate: str = "192k"
    sample_rate: int = 48000
    resolution: str = "source"  # source | 3840x2160 | 2560x1440 | 1920x1080 | 1280x720 | 1080x1920
    fps: str = "source"         # source | 24 | 30 | 60
    encoder_preset: str = "medium"


EXPORT_PRESETS: dict[str, ExportPreset] = {
    "source": ExportPreset("source", "Giữ nguyên nguồn (Khuyên dùng)", "Bảo toàn độ phân giải & FPS gốc, H.264 CRF 18, AAC 192k 48kHz.", crf=18),
    "high": ExportPreset("high", "Chất lượng cao (Master)", "Bitrate cao, sắc nét tối đa cho lưu trữ & phát sóng.", crf=16, audio_bitrate="256k"),
    "compact": ExportPreset("compact", "Dung lượng thấp", "Tối ưu dung lượng chia sẻ nhanh, vẫn rõ nét chữ phụ đề.", crf=23, audio_bitrate="128k"),
    "youtube": ExportPreset("youtube", "YouTube 1080p", "Chuẩn MP4 H.264 1920×1080, AAC 192kbps 48kHz.", resolution="1920x1080", crf=18),
    "vertical": ExportPreset("vertical", "Video dọc (9:16 TikTok / Shorts)", "Định dạng dọc 1080×1920 tối ưu phụ đề vùng an toàn.", resolution="1080x1920", crf=19),
    "custom": ExportPreset("custom", "Tùy chỉnh nâng cao", "Toàn quyền chọn codec, CRF, preset, FPS, pixel format & GPU.", crf=18),
}


@dataclass
class ExportOptions:
    input_video: Path
    output_path: Path
    preset_id: str = "source"
    dub_audio_path: Path | None = None
    subtitle_path: Path | None = None
    hardsub: bool = True
    subtitle_embed_mode: str = "hardsub"  # hardsub | nosub | softsub
    subtitle_track_choice: str = "S2"  # S2 | S1 | bilingual | none
    include_dub_audio: bool = True
    include_original_audio: bool = True
    include_bgm: bool = False
    export_orig_srt: bool = False
    export_vi_srt: bool = False
    export_styled_ass: bool = False
    export_ai_audio: bool = False
    export_orig_audio: bool = False
    export_timeline_json: bool = False
    segments: list = field(default_factory=list)
    timeline_snapshot: dict = field(default_factory=dict)
    use_gpu: bool = True
    video_codec: str = "h264"
    crf: int = 18
    audio_bitrate: str = "192k"
    sample_rate: int = 48000
    resolution: str = "source"
    fps: str = "source"
    encoder_preset: str = "medium"
    pixel_format: str = "yuv420p"


@dataclass
class ExportVerificationReport:
    ok: bool
    output_path: str
    exists: bool = False
    size_bytes: int = 0
    has_video: bool = False
    has_audio: bool = False
    width: int = 0
    height: int = 0
    duration_sec: float = 0.0
    source_duration_sec: float = 0.0
    duration_delta_sec: float = 0.0
    encoder_used: str = ""
    sidecar_files: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    error: str = ""


class VideoExportService:
    """Dịch vụ xuất video chuẩn FFmpeg (NVENC/QSV/AMF/CPU fallback) + hậu kiểm FFprobe bắt buộc."""

    def __init__(self, ffmpeg_path: str = "ffmpeg", ffprobe_path: str = "ffprobe") -> None:
        self.ffmpeg = shutil.which(ffmpeg_path) or ffmpeg_path
        self.ffprobe = shutil.which(ffprobe_path) or ffprobe_path

    @staticmethod
    def resolve_output_pixels(resolution_label: str, aspect_ratio: str = "16:9") -> tuple[int, int]:
        """Tính kích thước pixel chính xác theo hướng video (VD: 1080p + 9:16 -> 1080x1920, 1080p + 16:9 -> 1920x1080)."""
        short_side_map = {
            "480p": 480,
            "720p": 720,
            "1080p": 1080,
            "1440p": 1440,
            "2k": 1440,
            "2160p": 2160,
            "4k": 2160,
        }
        ratio_map = {
            "16:9": (16, 9),
            "9:16": (9, 16),
            "1:1": (1, 1),
            "4:5": (4, 5),
            "4:3": (4, 3),
        }
        low_res = (resolution_label or "1080p").strip().lower()
        if "x" in low_res:
            parts = low_res.split("x", 1)
            if parts[0].isdigit() and parts[1].isdigit():
                return int(parts[0]), int(parts[1])
        short_side = short_side_map.get(low_res, 1080)
        rw, rh = ratio_map.get((aspect_ratio or "16:9").strip(), (16, 9))
        if rw >= rh:
            h = short_side
            w = int(round(h * rw / rh))
        else:
            w = short_side
            h = int(round(w * rh / rw))
        # FFmpeg H.264/HEVC yêu cầu kích thước chẵn
        return (w - (w % 2), h - (h % 2))

    @staticmethod
    def preflight_validate(opts: ExportOptions, dirty_cue_indices: list[int] | None = None) -> tuple[bool, list[str], list[str]]:
        """Kiểm tra tiền xuất video: tệp nguồn, không ghi đè video gốc, audio/phụ đề thiếu và câu chưa tạo lại."""
        errors: list[str] = []
        warnings: list[str] = []
        if not opts.input_video or not Path(opts.input_video).is_file():
            errors.append(f"Không tìm thấy video nguồn: {opts.input_video}")
        if not opts.output_path:
            errors.append("Chưa chỉ định đường dẫn tệp video đầu ra.")
        elif opts.input_video and Path(opts.output_path).resolve() == Path(opts.input_video).resolve():
            errors.append("Không được ghi đè trực tiếp lên tệp video nguồn. Hãy chọn tên hoặc thư mục đầu ra khác.")
        if opts.dub_audio_path is not None and not Path(opts.dub_audio_path).is_file():
            errors.append(f"Thiếu tệp âm thanh lồng tiếng: {opts.dub_audio_path}")
        if opts.subtitle_path is not None and not Path(opts.subtitle_path).is_file():
            warnings.append(f"Không tìm thấy tệp phụ đề phụ trợ: {opts.subtitle_path}")
        if dirty_cue_indices:
            warnings.append(
                f"Có {len(dirty_cue_indices)} câu thoại đã sửa nhưng chưa tạo lại audio (dòng: {', '.join(str(i + 1) for i in dirty_cue_indices[:5])})."
            )
        return (len(errors) == 0), errors, warnings

    def preflight_render_check(
        self,
        opts: ExportOptions,
        *,
        segments: list | None = None,
        video_duration_ms: int = 0,
        min_free_mb: int = 150,
    ) -> tuple[bool, list[str], list[str]]:
        """Kiểm tra tiền Render đầy đủ 10 tiêu chí (§10):
        1. Video nguồn còn tồn tại
        2. Tất cả ID phụ đề hợp lệ
        3. Không còn câu bắt buộc chưa dịch / sót chữ Trung
        4. Không còn giọng đọc bắt buộc bị thiếu
        5. Không có audio bị hỏng / rỗng
        6. Không sử dụng giọng đọc cũ sai nội dung (STALE_AUDIO)
        7. Không có lỗi timestamp nghiêm trọng
        8. Không có lỗi chồng tiếng ngoài dự kiến
        9. Đủ dung lượng ổ đĩa đích
        10. Bộ mã hóa hoạt động được
        """
        ok_base, errors, warnings = self.preflight_validate(opts)

        # 9. Kiểm tra dung lượng ổ đĩa
        try:
            out_dir = Path(opts.output_path).parent
            check_dir = out_dir if out_dir.exists() else Path.cwd()
            free_mb = shutil.disk_usage(str(check_dir)).free / (1024 * 1024)
            if free_mb < min_free_mb:
                errors.append(f"Dung lượng ổ đĩa trống không đủ ({free_mb:.0f} MB < {min_free_mb} MB tối thiểu).")
        except Exception:
            pass

        # 10. Kiểm tra bộ mã hóa FFmpeg
        try:
            enc = self.detect_best_video_encoder(opts.video_codec, allow_gpu=opts.use_gpu)
            if not enc:
                errors.append("Không tìm thấy bộ mã hóa video khả dụng (FFmpeg).")
        except Exception as exc:
            errors.append(f"Bộ mã hóa video không sẵn sàng: {exc}")

        # 2..8. Kiểm tra toàn bộ câu phụ đề & giọng đọc thực tế qua cue_audit
        if segments:
            from core.dubbing.cue_audit import audit_dubbing_cues

            seen_ids: set[str] = set()
            dup_id_cnt = 0
            bad_ts_cnt = 0
            for s in segments:
                cid = getattr(s, "stable_id", getattr(s, "cue_id", ""))
                if not cid:
                    dup_id_cnt += 1
                elif cid in seen_ids:
                    dup_id_cnt += 1
                else:
                    seen_ids.add(cid)
                st_ms = int(getattr(s, "start_ms", 0) or 0)
                en_ms = int(getattr(s, "end_ms", 0) or 0)
                if en_ms <= st_ms:
                    bad_ts_cnt += 1

            if dup_id_cnt > 0:
                errors.append(f"Có {dup_id_cnt} câu phụ đề bị thiếu hoặc trùng ID.")
            if bad_ts_cnt > 0:
                errors.append(f"Có {bad_ts_cnt} câu có lỗi timestamp nghiêm trọng (end_ms <= start_ms).")

            summ = audit_dubbing_cues(segments, video_duration_ms=video_duration_ms)
            need_translation = (opts.subtitle_embed_mode != "nosub") and (opts.subtitle_track_choice in ("S2", "bilingual"))
            if need_translation:
                if summ.missing_translation_count > 0:
                    errors.append(f"Còn {summ.missing_translation_count} câu bắt buộc chưa có bản dịch.")
                if summ.chinese_remaining_count > 0:
                    errors.append(f"Còn {summ.chinese_remaining_count} câu vẫn còn sót chữ tiếng Trung.")
            if opts.include_dub_audio:
                stale_cnt = sum(1 for it in summ.issues if not it.ignored and it.code == "STALE_AUDIO")
                if stale_cnt > 0:
                    errors.append(f"Có {stale_cnt} câu đang dùng giọng đọc cũ không khớp lời thoại mới.")
                miss_audio_cnt = sum(1 for it in summ.issues if not it.ignored and it.code in ("MISSING_AUDIO", "UNREADABLE_AUDIO"))
                if miss_audio_cnt > 0:
                    errors.append(f"Có {miss_audio_cnt} câu bị thiếu hoặc hỏng tệp âm thanh giọng đọc.")
                if summ.overlap_count > 0:
                    warnings.append(f"Phát hiện {summ.overlap_count} vị trí chồng tiếng giữa các câu cùng nhân vật.")
                if summ.timing_drift_count > 0:
                    warnings.append(f"Có {summ.timing_drift_count} câu bị lệch thời lượng vượt ngưỡng ±120 ms.")

        return (len(errors) == 0), errors, warnings

    @staticmethod
    def normalize_export_filename(
        raw_name: str,
        *,
        ext: str = "mp4",
        target_dir: Path | None = None,
        source_video: Path | None = None,
    ) -> tuple[bool, Path | str, str]:
        """Chuẩn hóa 'Tên video' xuất theo §10:
        - Không lặp đuôi (Tap_01 và Tap_01.mp4 đều ra Tap_01.mp4).
        - Chặn tên rỗng, ký tự không hợp lệ, tên dành riêng Windows (CON/PRN/AUX/NUL/COM1..9/LPT1..9) và ký tự đường dẫn.
        - Nếu trùng tệp tại target_dir -> đề xuất hậu tố tăng dần (_1, _2...).
        - Cấm ghi đè video nguồn kể cả khi đường dẫn tương đương.
        """
        import re

        clean_ext = (ext or "mp4").strip().lstrip(".").lower() or "mp4"
        name = (raw_name or "").strip()
        if not name:
            return False, "", "Tên video không được để trống."
        if "/" in name or "\\" in name or ".." in name:
            return False, "", "Tên video không được chứa ký tự đường dẫn (/, \\, ..)."
        if re.search(r'[<>:"|?*\x00-\x1f]', name):
            return False, "", 'Tên video chứa ký tự không hợp lệ (< > : " | ? *).'

        # Bỏ đuôi trùng nếu người dùng gõ sẵn .mp4
        suffix = f".{clean_ext}"
        stem = name[:-len(suffix)] if name.lower().endswith(suffix) else name
        stem = stem.strip().rstrip(".")
        if not stem:
            return False, "", "Tên video không hợp lệ."

        reserved = {
            "CON", "PRN", "AUX", "NUL",
            *(f"COM{i}" for i in range(1, 10)),
            *(f"LPT{i}" for i in range(1, 10)),
        }
        if stem.upper() in reserved:
            return False, "", f"'{stem}' là tên dành riêng của hệ thống Windows."

        filename = f"{stem}{suffix}"
        if target_dir is None:
            return True, filename, ""

        out_dir = Path(target_dir)
        cand = out_dir / filename
        src_res = Path(source_video).resolve() if source_video is not None else None
        if src_res is not None and cand.resolve() == src_res:
            return False, "", "Không được ghi đè lên tệp video nguồn. Hãy đổi tên video khác."

        if cand.exists():
            counter = 1
            while True:
                alt = out_dir / f"{stem}_{counter}{suffix}"
                if not alt.exists() and (src_res is None or alt.resolve() != src_res):
                    cand = alt
                    break
                counter += 1
        return True, cand, ""

    def probe_media(self, path: Path) -> dict:
        if not path.is_file():
            return {}
        proc = subprocess.run(
            [
                self.ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration,size:stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            **no_window_kwargs(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        try:
            return json.loads(proc.stdout)
        except Exception:
            return {}

    def detect_best_video_encoder(self, codec: str = "h264", allow_gpu: bool = True) -> str:
        if not allow_gpu:
            return "libx265" if codec == "hevc" else "libx264"
        candidates = (
            ["hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"]
            if codec == "hevc"
            else ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"]
        )
        for enc in candidates[:-1]:
            probe = subprocess.run(
                [
                    self.ffmpeg,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=256x256:d=0.1",
                    "-frames:v",
                    "1",
                    "-c:v",
                    enc,
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                check=False,
                **no_window_kwargs(),
            )
            if probe.returncode == 0:
                return enc
        return candidates[-1]

    def build_ffmpeg_command(self, opts: ExportOptions, encoder: str) -> list[str]:
        cmd = [self.ffmpeg, "-y", "-i", str(opts.input_video)]
        next_input_idx = 1
        has_ext_audio = opts.dub_audio_path is not None and opts.dub_audio_path.is_file()
        audio_input_idx = -1
        if has_ext_audio:
            cmd.extend(["-i", str(opts.dub_audio_path)])
            audio_input_idx = next_input_idx
            next_input_idx += 1

        embed_mode = (opts.subtitle_embed_mode or ("hardsub" if opts.hardsub else "nosub")).strip().lower()
        if not opts.hardsub and embed_mode == "hardsub":
            embed_mode = "nosub"
        has_sub_file = opts.subtitle_path is not None and opts.subtitle_path.is_file()
        softsub_input_idx = -1
        if embed_mode == "softsub" and has_sub_file:
            cmd.extend(["-i", str(opts.subtitle_path)])
            softsub_input_idx = next_input_idx
            next_input_idx += 1

        vf_filters: list[str] = []
        if opts.resolution and opts.resolution != "source" and "x" in opts.resolution:
            w, h = opts.resolution.lower().split("x", 1)
            vf_filters.append(f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black")

        if embed_mode == "hardsub" and has_sub_file:
            sub_esc = str(opts.subtitle_path.resolve()).replace("\\", "/").replace(":", "\\:")
            if opts.subtitle_path.suffix.lower() == ".ass":
                vf_filters.append(f"ass='{sub_esc}'")
            else:
                vf_filters.append(f"subtitles='{sub_esc}'")

        if vf_filters:
            cmd.extend(["-vf", ",".join(vf_filters)])

        if opts.fps and opts.fps != "source":
            cmd.extend(["-r", str(opts.fps), "-vsync", "cfr"])

        cmd.extend(["-map", "0:v:0"])
        if has_ext_audio and audio_input_idx >= 0:
            cmd.extend(["-map", f"{audio_input_idx}:a:0"])
        else:
            cmd.extend(["-map", "0:a:0?"])
        if softsub_input_idx >= 0:
            cmd.extend(["-map", f"{softsub_input_idx}:0", "-c:s", "mov_text"])

        # Video encoder params
        cmd.extend(["-c:v", encoder, "-pix_fmt", opts.pixel_format])
        if "nvenc" in encoder:
            cmd.extend(["-preset", "p4", "-cq", str(opts.crf), "-rc", "vbr"])
        elif encoder in ("libx264", "libx265"):
            cmd.extend(["-preset", opts.encoder_preset, "-crf", str(opts.crf)])

        # Audio params (chuẩn AAC 192kbps 48kHz — KHÔNG dùng -shortest gây mất nội dung!)
        cmd.extend(["-c:a", "aac", "-b:a", opts.audio_bitrate, "-ar", str(opts.sample_rate), "-ac", "2"])
        cmd.extend(["-movflags", "+faststart", str(opts.output_path)])
        return cmd

    def verify_output(
        self,
        output_path: Path,
        source_path: Path,
        expect_audio: bool = True,
        encoder_used: str = "",
    ) -> ExportVerificationReport:
        rep = ExportVerificationReport(ok=False, output_path=str(output_path), encoder_used=encoder_used)
        if not output_path.is_file():
            rep.error = "Tệp video đầu ra không tồn tại sau khi xuất."
            return rep
        rep.exists = True
        rep.size_bytes = output_path.stat().st_size
        if rep.size_bytes < 1024:
            rep.error = "Tệp video đầu ra quá nhỏ hoặc bị hỏng."
            return rep

        out_info = self.probe_media(output_path)
        src_info = self.probe_media(source_path)
        streams = out_info.get("streams") or []
        for s in streams:
            ctype = s.get("codec_type")
            if ctype == "video":
                rep.has_video = True
                rep.width = int(s.get("width") or 0)
                rep.height = int(s.get("height") or 0)
            elif ctype == "audio":
                rep.has_audio = True

        rep.duration_sec = float((out_info.get("format") or {}).get("duration") or 0.0)
        rep.source_duration_sec = float((src_info.get("format") or {}).get("duration") or 0.0)
        rep.duration_delta_sec = abs(rep.duration_sec - rep.source_duration_sec)

        if not rep.has_video:
            rep.error = "Video đầu ra không có luồng hình ảnh hợp lệ."
            return rep
        if expect_audio and not rep.has_audio:
            rep.error = "Video đầu ra bị thiếu luồng âm thanh."
            return rep
        if rep.source_duration_sec > 0.5 and rep.duration_delta_sec > max(1.5, rep.source_duration_sec * 0.08):
            rep.warnings.append(
                f"Chênh lệch thời lượng {rep.duration_delta_sec:.2f}s so với video gốc ({rep.source_duration_sec:.2f}s)."
            )

        rep.ok = True
        return rep

    def export_video(
        self,
        opts: ExportOptions,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> ExportVerificationReport:
        if on_progress:
            on_progress(5, "Đang phân tích video nguồn & chọn bộ mã hóa tối ưu...")
        opts.output_path.parent.mkdir(parents=True, exist_ok=True)
        src_info = self.probe_media(opts.input_video)
        src_has_audio = any(s.get("codec_type") == "audio" for s in (src_info.get("streams") or []))
        expect_audio = src_has_audio or (opts.dub_audio_path is not None and opts.dub_audio_path.is_file())

        encoder = self.detect_best_video_encoder(opts.video_codec, allow_gpu=opts.use_gpu)
        if on_progress:
            on_progress(15, f"Đang xuất video bằng {encoder}...")

        cmd = self.build_ffmpeg_command(opts, encoder)
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, **no_window_kwargs())
        if proc.returncode != 0 and encoder != "libx264":
            # Tự động fallback sang CPU libx264 khi GPU encoder gặp sự cố
            encoder = "libx264"
            if on_progress:
                on_progress(30, "GPU encoder gặp lỗi — tự động chuyển sang CPU libx264...")
            cmd = self.build_ffmpeg_command(opts, encoder)
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, **no_window_kwargs())

        if proc.returncode != 0:
            return ExportVerificationReport(
                ok=False,
                output_path=str(opts.output_path),
                encoder_used=encoder,
                error=f"FFmpeg xuất video thất bại: {(proc.stderr or '')[-300:]}",
            )

        if on_progress:
            on_progress(85, "Đang xuất các tệp phụ đề / âm thanh / timeline đi kèm...")
        sidecars = self._export_sidecar_assets(opts)

        if on_progress:
            on_progress(92, "Đang kiểm tra đầu ra bằng FFprobe (hình ảnh, âm thanh, thời lượng)...")
        rep = self.verify_output(opts.output_path, opts.input_video, expect_audio=expect_audio, encoder_used=encoder)
        rep.sidecar_files = sidecars
        if on_progress:
            on_progress(100, "Xuất video & kiểm định hoàn tất!" if rep.ok else rep.error)
        return rep

    def _export_sidecar_assets(self, opts: ExportOptions) -> list[str]:
        """Xuất đầy đủ các tệp phụ trợ tùy chọn theo §12 (SRT gốc, SRT dịch, ASS giữ định dạng, Audio AI/Gốc, Timeline JSON)."""
        created: list[str] = []
        base = opts.output_path.with_suffix("")
        try:
            from core.models import SubtitleDocument
            from core.subtitle_io import export_subtitle

            if opts.export_orig_srt and opts.segments:
                p = Path(f"{base}_orig.srt")
                export_subtitle(SubtitleDocument(format="srt", source_path=str(p), segments=opts.segments), p, use_translated=False)
                created.append(str(p))
            if opts.export_vi_srt and opts.segments:
                p = Path(f"{base}_vi.srt")
                export_subtitle(SubtitleDocument(format="srt", source_path=str(p), segments=opts.segments), p, use_translated=True)
                created.append(str(p))
        except Exception:
            pass

        if opts.export_styled_ass and opts.subtitle_path and opts.subtitle_path.is_file() and opts.subtitle_path.suffix.lower() == ".ass":
            p_ass = Path(f"{base}_styled.ass")
            try:
                if p_ass.resolve() != opts.subtitle_path.resolve():
                    shutil.copy2(opts.subtitle_path, p_ass)
                created.append(str(p_ass))
            except Exception:
                pass

        if opts.export_ai_audio and opts.dub_audio_path and opts.dub_audio_path.is_file():
            p_ai = Path(f"{base}_ai_voice{opts.dub_audio_path.suffix}")
            try:
                if p_ai.resolve() != opts.dub_audio_path.resolve():
                    shutil.copy2(opts.dub_audio_path, p_ai)
                created.append(str(p_ai))
            except Exception:
                pass

        if opts.export_orig_audio and opts.input_video.is_file():
            p_oa = Path(f"{base}_orig_audio.wav")
            try:
                res = subprocess.run(
                    [self.ffmpeg, "-y", "-i", str(opts.input_video), "-vn", "-acodec", "pcm_s16le", "-ar", str(opts.sample_rate), str(p_oa)],
                    capture_output=True,
                    timeout=60,
                    **no_window_kwargs(),
                )
                if res.returncode == 0 and p_oa.is_file() and p_oa.stat().st_size > 128:
                    created.append(str(p_oa))
            except Exception:
                pass

        if opts.export_timeline_json:
            p_tl = Path(f"{base}_timeline.json")
            try:
                payload = dict(opts.timeline_snapshot or {})
                if "segments" not in payload and opts.segments:
                    payload["segments"] = [
                        {
                            "index": getattr(s, "index", 0),
                            "cue_id": getattr(s, "stable_id", getattr(s, "cue_id", "")),
                            "start_ms": getattr(s, "start_ms", 0),
                            "end_ms": getattr(s, "end_ms", 0),
                            "source_text": getattr(s, "source_text", ""),
                            "translated_text": getattr(s, "translated_text", ""),
                            "dubbing_text": getattr(s, "dubbing_text", ""),
                            "speaker_id": getattr(s, "speaker_id", "NV1"),
                        }
                        for s in opts.segments
                    ]
                p_tl.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                created.append(str(p_tl))
            except Exception:
                pass

        return created
