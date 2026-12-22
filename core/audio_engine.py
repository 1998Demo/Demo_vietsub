from __future__ import annotations

import os
import shutil
import struct
import subprocess
import tempfile
import wave
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from core.subprocess_utils import no_window_kwargs


def _discover_winget_binary(exe_name: str) -> str | None:
    local_app = os.environ.get("LOCALAPPDATA")
    if not local_app:
        return None
    pkg_root = Path(local_app) / "Microsoft" / "WinGet" / "Packages"
    if not pkg_root.exists():
        return None
    for match in pkg_root.glob(f"Gyan.FFmpeg*/**/bin/{exe_name}"):
        if match.is_file():
            return str(match)
    return None


class AudioEngine:
    """Xử lý âm thanh bằng FFmpeg (đo thời lượng, chỉnh tốc độ atempo, ghép track theo timeline).

    Có cơ chế xử lý WAV thuần Python làm dự phòng cho dữ liệu PCM 16-bit khi FFmpeg chưa sẵn sàng.
    """

    def __init__(self, ffmpeg_path: str = "ffmpeg") -> None:
        self.ffmpeg_path = ffmpeg_path

    def _resolve_ffmpeg(self) -> str | None:
        if Path(self.ffmpeg_path).is_file():
            return self.ffmpeg_path
        found = shutil.which(self.ffmpeg_path)
        if found:
            return found
        if self.ffmpeg_path.lower() in ("ffmpeg", "ffmpeg.exe"):
            return _discover_winget_binary("ffmpeg.exe")
        return None

    def _resolve_ffprobe(self) -> str | None:
        found = shutil.which("ffprobe")
        if found:
            return found
        ff = self._resolve_ffmpeg()
        if ff:
            cand = Path(ff).with_name("ffprobe.exe" if Path(ff).suffix.lower() == ".exe" else "ffprobe")
            if cand.is_file():
                return str(cand)
        return _discover_winget_binary("ffprobe.exe")

    def is_ffmpeg_available(self) -> bool:
        return self._resolve_ffmpeg() is not None

    def get_duration_ms(self, audio_path: Path) -> int:
        p = Path(audio_path)
        if not p.exists():
            return 0
        if p.suffix.lower() == ".wav":
            try:
                with wave.open(str(p), "rb") as wf:
                    frames = wf.getnframes()
                    rate = wf.getframerate()
                    if rate > 0:
                        return int(round((frames / rate) * 1000))
            except Exception:
                pass
        ffprobe = self._resolve_ffprobe()
        if ffprobe:
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "default=noprint_wrappers=1:nokey=1",
                    str(p),
                ],
                capture_output=True,
                text=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                try:
                    return int(round(float(proc.stdout.strip()) * 1000))
                except ValueError:
                    pass
        return 0

    @staticmethod
    def _build_atempo_chain(speed: float) -> str:
        factors: list[float] = []
        remaining = max(0.25, min(4.0, float(speed)))
        while remaining > 2.0:
            factors.append(2.0)
            remaining /= 2.0
        while remaining < 0.5:
            factors.append(0.5)
            remaining /= 0.5
        factors.append(remaining)
        return ",".join(f"atempo={f:.4f}" for f in factors)

    def adjust_speed(self, input_path: Path, output_path: Path, speed: float) -> Path:
        in_p = Path(input_path)
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        if abs(speed - 1.0) < 0.01:
            if in_p.resolve() != out_p.resolve():
                shutil.copy2(in_p, out_p)
            return out_p

        ffmpeg_bin = self._resolve_ffmpeg()
        if ffmpeg_bin:
            atempo = self._build_atempo_chain(speed)
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-i",
                    str(in_p),
                    "-filter:a",
                    atempo,
                    str(out_p),
                ],
                capture_output=True,
                text=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode == 0 and out_p.exists():
                return out_p

        # Dự phòng cho file WAV PCM 16-bit mono: nén/giãn tuyến tính để test không phụ thuộc PATH
        if in_p.suffix.lower() == ".wav":
            return self._resample_wav_speed(in_p, out_p, speed)

        shutil.copy2(in_p, out_p)
        return out_p

    @staticmethod
    def _resample_wav_speed(in_p: Path, out_p: Path, speed: float) -> Path:
        with wave.open(str(in_p), "rb") as wf:
            params = wf.getparams()
            raw = wf.readframes(params.nframes)
        if params.sampwidth != 2 or params.nchannels != 1:
            shutil.copy2(in_p, out_p)
            return out_p
        sample_count = len(raw) // 2
        if sample_count == 0:
            shutil.copy2(in_p, out_p)
            return out_p
        samples = struct.unpack(f"<{sample_count}h", raw)
        new_count = max(1, int(round(sample_count / speed)))
        out_samples = [
            samples[min(sample_count - 1, int(i * speed))]
            for i in range(new_count)
        ]
        with wave.open(str(out_p), "wb") as out_wf:
            out_wf.setparams(params)
            out_wf.writeframes(struct.pack(f"<{len(out_samples)}h", *out_samples))
        return out_p

    def _validate_clip_readable(self, clip_path: Path, line_label: str) -> int:
        """Kiểm tra file âm thanh tồn tại, không rỗng và đọc được; trả về thời lượng (ms)."""
        if not clip_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy file âm thanh của {line_label}: {clip_path}")
        size = clip_path.stat().st_size
        if size <= 0 or (clip_path.suffix.lower() == ".wav" and size <= 44):
            raise ValueError(f"File âm thanh của {line_label} bị rỗng hoặc hỏng ({size} bytes): {clip_path}")
        dur_ms = self.get_duration_ms(clip_path)
        if dur_ms <= 0:
            raise ValueError(f"Không thể đọc thời lượng âm thanh của {line_label} (file hỏng hoặc sai định dạng): {clip_path}")
        return dur_ms

    def _ffmpeg_merge_chunk(
        self,
        ffmpeg_bin: str,
        chunk: list[tuple[int, Path]],
        out_wav: Path,
        sample_rate: int,
        channels: int,
        total_duration_ms: int | None = None,
    ) -> Path:
        ch_layout = "mono" if channels == 1 else "stereo"
        cmd: list[str] = [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error"]
        filter_parts: list[str] = []
        labels: list[str] = []
        for idx, (start_ms, clip_path) in enumerate(chunk):
            cmd.extend(["-i", str(clip_path)])
            lbl = f"a{idx}"
            delay_arg = f"{start_ms}" if channels == 1 else f"{start_ms}|{start_ms}"
            filter_parts.append(
                f"[{idx}:a]aresample={sample_rate},aformat=channel_layouts={ch_layout},adelay={delay_arg}[{lbl}]"
            )
            labels.append(f"[{lbl}]")

        if len(chunk) > 1:
            mix = f"{''.join(labels)}amix=inputs={len(chunk)}:duration=longest:normalize=0,alimiter=limit=0.95[mixed]"
        else:
            mix = f"{labels[0]}alimiter=limit=0.95[mixed]"
        filter_parts.append(mix)

        if total_duration_ms is not None and total_duration_ms > 0:
            dur_s = total_duration_ms / 1000.0
            filter_parts.append(f"[mixed]apad=whole_dur={dur_s:.3f}[out]")
        else:
            filter_parts.append("[mixed]acopy[out]")

        cmd.extend([
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[out]",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ])
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
        if proc.returncode != 0 or not out_wav.is_file():
            err = (proc.stderr or "").strip()[:300]
            raise RuntimeError(f"FFmpeg ghép âm thanh thất bại: {err or 'mã lỗi ' + str(proc.returncode)}")
        return out_wav

    def merge_segments_to_timeline(
        self,
        clips: Sequence[Any],
        output_path: Path,
        *,
        sample_rate: int = 24000,
        channels: int = 1,
        overlap_mode: str = "mix",
        total_duration_ms: int | None = None,
        control: Any | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        """Ghép các đoạn âm thanh TTS vào đúng mốc thời gian trên Timeline thành 1 file WAV hoàn chỉnh.

        Hỗ trợ đầu vào dạng:
        - list[(start_ms, Path)]
        - list[(start_ms, Path, line_id)]
        - list[Segment] (đọc start_ms, tts_audio_path, index)
        """
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        channels = 1 if int(channels) <= 1 else 2

        # 1. Chuẩn hóa & kiểm tra đầu vào (báo chính xác ID dòng gặp lỗi)
        normalized: list[tuple[int, int, Path, int]] = []  # (start_ms, line_id, path, dur_ms)
        for pos, item in enumerate(clips, start=1):
            if control is not None:
                control.check_point()
            if hasattr(item, "start_ms") and hasattr(item, "tts_audio_path"):
                raw_start = int(item.start_ms)
                raw_path = str(item.tts_audio_path or "").strip()
                line_id = int(getattr(item, "index", pos))
                if not raw_path:
                    continue
                clip_path = Path(raw_path)
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                raw_start = int(item[0])
                clip_path = Path(item[1])
                line_id = int(item[2]) if len(item) >= 3 else pos
            else:
                raise ValueError(f"Định dạng đoạn âm thanh không hợp lệ tại vị trí #{pos}: {item!r}")

            line_label = f"dòng #{line_id}"
            if raw_start < 0:
                raise ValueError(f"Timestamp không hợp lệ ({raw_start}ms < 0) tại {line_label}.")
            dur_ms = self._validate_clip_readable(clip_path, line_label)
            normalized.append((raw_start, line_id, clip_path, dur_ms))

        if not normalized:
            dur_s = max(0.2, (total_duration_ms / 1000.0) if (total_duration_ms and total_duration_ms > 0) else 0.2)
            with wave.open(str(out_p), "wb") as wf:
                wf.setnchannels(channels)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(b"\x00\x00" * int(sample_rate * dur_s) * channels)
            return out_p

        # 2. Sắp xếp theo timestamp gốc (tăng dần)
        normalized.sort(key=lambda x: (x[0], x[1]))

        # 3. Xử lý chồng lấn theo cấu hình (không cắt âm tiết cuối câu)
        placed: list[tuple[int, Path]] = []
        cursor_end_ms = 0
        for start_ms, _line_id, clip_path, dur_ms in normalized:
            actual_start = start_ms
            if overlap_mode == "shift" and actual_start < cursor_end_ms:
                actual_start = cursor_end_ms
            placed.append((actual_start, clip_path))
            cursor_end_ms = max(cursor_end_ms, actual_start + dur_ms)

        ffmpeg_bin = self._resolve_ffmpeg()
        if ffmpeg_bin:
            chunk_size = 32
            if len(placed) <= chunk_size:
                if on_progress:
                    on_progress(1, 2, f"Đang ghép {len(placed)} câu thoại vào Timeline...")
                self._ffmpeg_merge_chunk(ffmpeg_bin, placed, out_p, sample_rate, channels, total_duration_ms)
                if on_progress:
                    on_progress(2, 2, f"Đã ghép xong {len(placed)} câu thoại.")
                return out_p

            # Ghép phân lô cho dự án dài (hàng trăm câu) để tránh tràn command-line & tiết kiệm RAM
            chunks = [placed[i : i + chunk_size] for i in range(0, len(placed), chunk_size)]
            total_steps = len(chunks) + 1
            with tempfile.TemporaryDirectory(prefix="hvsub_merge_") as tmp_dir:
                chunk_files: list[tuple[int, Path]] = []
                for ci, ch in enumerate(chunks, start=1):
                    if control is not None:
                        control.check_point()
                    if on_progress:
                        on_progress(ci - 1, total_steps, f"Đang ghép lô âm thanh {ci}/{len(chunks)}...")
                    ch_wav = Path(tmp_dir) / f"chunk_{ci:03d}.wav"
                    self._ffmpeg_merge_chunk(ffmpeg_bin, ch, ch_wav, sample_rate, channels, None)
                    chunk_files.append((0, ch_wav))
                if control is not None:
                    control.check_point()
                if on_progress:
                    on_progress(len(chunks), total_steps, "Đang tổng hợp file âm thanh hoàn chỉnh...")
                self._ffmpeg_merge_chunk(ffmpeg_bin, chunk_files, out_p, sample_rate, channels, total_duration_ms)
                if on_progress:
                    on_progress(total_steps, total_steps, f"Đã ghép xong {len(placed)} câu thoại.")
                return out_p

        # 4. Dự phòng thuần Python cho WAV PCM 16-bit khi máy không có FFmpeg
        decoded: list[tuple[int, list[int], int]] = []
        max_end_samples = int(round(((total_duration_ms or 0) / 1000.0) * sample_rate))
        target_rate = sample_rate
        for start_ms, clip_path in placed:
            if control is not None:
                control.check_point()
            if clip_path.suffix.lower() != ".wav":
                raise RuntimeError(f"Cần FFmpeg để ghép file định dạng {clip_path.suffix}: {clip_path}")
            with wave.open(str(clip_path), "rb") as wf:
                if wf.getsampwidth() != 2 or wf.getnchannels() != 1:
                    raise RuntimeError(f"Cần FFmpeg để chuyển đổi WAV {wf.getnchannels()} kênh: {clip_path}")
                target_rate = wf.getframerate()
                raw = wf.readframes(wf.getnframes())
                count = len(raw) // 2
                samples = list(struct.unpack(f"<{count}h", raw)) if count else []
            start_sample = int(round((start_ms / 1000.0) * target_rate))
            max_end_samples = max(max_end_samples, start_sample + len(samples))
            decoded.append((start_sample, samples, target_rate))

        mix_buf = [0] * max(1, max_end_samples)
        for start_sample, samples, _ in decoded:
            for i, s in enumerate(samples):
                pos = start_sample + i
                if pos < len(mix_buf):
                    val = mix_buf[pos] + s
                    mix_buf[pos] = max(-32768, min(32767, val))

        with wave.open(str(out_p), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(target_rate)
            wf.writeframes(struct.pack(f"<{len(mix_buf)}h", *mix_buf))
        return out_p

    def merge_timeline_wav(self, clips: list[tuple[int, Path]], output_path: Path, sample_rate: int = 24000) -> Path:
        """Tương thích ngược cho TTSPipeline cũ: ủy quyền sang merge_segments_to_timeline()."""
        valid = [(max(0, int(start_ms)), Path(p)) for start_ms, p in clips if Path(p).is_file()]
        return self.merge_segments_to_timeline(valid, output_path, sample_rate=sample_rate)
