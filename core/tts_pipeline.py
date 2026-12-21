from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

from core.audio_engine import AudioEngine
from core.models import CharacterVoiceConfig, Segment, SynthesisOptions
from core.task_queue import TaskControl
from core.tts_cache import TTSCache
from providers.tts.base import TTSProvider


class VoiceCloneConsentRequiredError(PermissionError):
    """Bắt buộc người dùng xác nhận đã được chủ giọng cho phép trước khi clone giọng."""


class TTSPipeline:
    """Pipeline tổng hợp giọng theo ID nhân vật, cache theo hash, khớp thời lượng phụ đề và xuất file."""

    def __init__(
        self,
        cache: TTSCache,
        audio_engine: AudioEngine,
        speed_min: float = 0.85,
        speed_max: float = 1.35,
    ) -> None:
        self.cache = cache
        self.audio_engine = audio_engine
        self.speed_min = float(speed_min)
        self.speed_max = float(speed_max)

    def synthesize_segment(
        self,
        provider: TTSProvider,
        segment: Segment,
        voice_cfg: CharacterVoiceConfig,
        output_dir: Path,
        compute_mode: str = "gpu",
        clone_consent_confirmed: bool = False,
    ) -> Segment:
        text = (segment.translated_text or segment.source_text).strip()
        if not text:
            segment.duration_warning = "Dòng rỗng, bỏ qua."
            return segment

        clone_ref = str(voice_cfg.extra_options.get("clone_reference_path", "") or "").strip()
        if clone_ref and not clone_consent_confirmed:
            raise VoiceCloneConsentRequiredError(
                "Cần người dùng xác nhận đã được chủ giọng cho phép trước khi clone giọng."
            )

        options = SynthesisOptions(
            speed=voice_cfg.speed,
            pitch=voice_cfg.pitch,
            compute_mode=compute_mode,
            clone_reference_path=clone_ref,
            clone_consent_confirmed=clone_consent_confirmed,
            extra=dict(voice_cfg.extra_options),
        )

        cache_opts = {
            "speed": round(options.speed, 3),
            "pitch": round(options.pitch, 3),
            "clone_ref": clone_ref,
        }
        key = self.cache.compute_key(provider.provider_id, voice_cfg.voice_id, text, cache_opts)
        cached_path = self.cache.get(key, ext=".wav") or self.cache.get(key, ext=".mp3")
        if cached_path is None:
            raw_bytes, ext = provider.synthesize(text, voice_cfg.voice_id, options)
            cached_path = self.cache.put(key, raw_bytes, ext=ext)

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        line_out = output_dir / f"line_{segment.index:04d}_{segment.speaker_id}{cached_path.suffix}"

        raw_dur_ms = self.audio_engine.get_duration_ms(cached_path)
        target_ms = segment.target_duration_ms
        applied_speed = 1.0
        warning = ""

        if target_ms > 0 and raw_dur_ms > target_ms:
            needed_speed = raw_dur_ms / target_ms
            if needed_speed <= self.speed_max:
                applied_speed = max(self.speed_min, needed_speed)
            else:
                applied_speed = self.speed_max
                est_after_ms = int(round(raw_dur_ms / applied_speed))
                warning = (
                    f"Câu quá dài ({raw_dur_ms}ms > {target_ms}ms). "
                    f"Đã tăng tốc tối đa {self.speed_max:.2f}x (~{est_after_ms}ms) nhưng vẫn vượt khung."
                )

        if abs(applied_speed - 1.0) >= 0.01:
            self.audio_engine.adjust_speed(cached_path, line_out, applied_speed)
            final_dur_ms = self.audio_engine.get_duration_ms(line_out)
        else:
            shutil.copy2(cached_path, line_out)
            final_dur_ms = raw_dur_ms

        segment.tts_audio_path = str(line_out)
        segment.tts_duration_ms = final_dur_ms
        segment.tts_speed_applied = round(applied_speed, 3)
        segment.duration_warning = warning
        return segment

    def synthesize_batch(
        self,
        provider_resolver: Callable[[str], TTSProvider],
        segments: list[Segment],
        voice_map: dict[str, CharacterVoiceConfig],
        default_voice: CharacterVoiceConfig,
        output_dir: Path,
        merged_output_path: Path | None = None,
        compute_mode: str = "gpu",
        clone_consent_confirmed: bool = False,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[list[Segment], Path | None]:
        total = len(segments)
        clips: list[tuple[int, Path]] = []

        for idx, seg in enumerate(segments, start=1):
            if control:
                control.check_point()
            vcfg = voice_map.get(seg.speaker_id, default_voice)
            provider = provider_resolver(vcfg.provider_id)
            if on_progress:
                on_progress(idx - 1, total, f"Đang tạo giọng câu {seg.index} ({seg.speaker_id})...")
            self.synthesize_segment(
                provider=provider,
                segment=seg,
                voice_cfg=vcfg,
                output_dir=output_dir,
                compute_mode=compute_mode,
                clone_consent_confirmed=clone_consent_confirmed,
            )
            if seg.tts_audio_path:
                clips.append((seg.start_ms, Path(seg.tts_audio_path)))
            if on_progress:
                on_progress(idx, total, f"Đã tạo giọng {idx}/{total} câu.")

        merged_path: Path | None = None
        if merged_output_path is not None and clips:
            if control:
                control.check_point()
            if on_progress:
                on_progress(total, total, "Đang ghép file lồng tiếng hoàn chỉnh...")
            merged_path = self.audio_engine.merge_timeline_wav(clips, merged_output_path)

        return segments, merged_path
