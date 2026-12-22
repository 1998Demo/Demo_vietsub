from __future__ import annotations

import os
import shutil
import struct
import subprocess
import wave
from pathlib import Path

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

    def merge_timeline_wav(self, clips: list[tuple[int, Path]], output_path: Path, sample_rate: int = 24000) -> Path:
        """Ghép danh sách (start_ms, audio_path) vào đúng mốc thời gian thành 1 file WAV."""
        out_p = Path(output_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        valid_clips = [(max(0, int(start_ms)), Path(p)) for start_ms, p in clips if Path(p).exists()]
        if not valid_clips:
            with wave.open(str(out_p), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(b"\x00\x00" * int(sample_rate * 0.2))
            return out_p

        ffmpeg_bin = self._resolve_ffmpeg()
        if ffmpeg_bin:
            cmd: list[str] = [ffmpeg_bin, "-y"]
            filter_parts: list[str] = []
            labels: list[str] = []
            for idx, (start_ms, clip_path) in enumerate(valid_clips):
                cmd.extend(["-i", str(clip_path)])
                lbl = f"a{idx}"
                filter_parts.append(
                    f"[{idx}:a]aresample={sample_rate},aformat=channel_layouts=mono,adelay={start_ms}|{start_ms}[{lbl}]"
                )
                labels.append(f"[{lbl}]")
            mix = (
                f"{''.join(labels)}amix=inputs={len(valid_clips)}:duration=longest:normalize=0[out]"
                if len(valid_clips) > 1
                else f"{labels[0]}acopy[out]"
            )
            filter_complex = ";".join(filter_parts + [mix])
            cmd.extend(["-filter_complex", filter_complex, "-map", "[out]", "-ar", str(sample_rate), "-ac", "1", str(out_p)])
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
            if proc.returncode == 0 and out_p.exists():
                return out_p

        # Dự phòng thuần Python cho WAV PCM 16-bit mono
        decoded: list[tuple[int, list[int], int]] = []
        max_end_samples = 0
        target_rate = sample_rate
        for start_ms, clip_path in valid_clips:
            if clip_path.suffix.lower() != ".wav":
                continue
            with wave.open(str(clip_path), "rb") as wf:
                if wf.getsampwidth() != 2 or wf.getnchannels() != 1:
                    continue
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
