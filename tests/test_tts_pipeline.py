from __future__ import annotations

from pathlib import Path

import pytest

from core.audio_engine import AudioEngine
from core.gpu_manager import GPUManager
from core.models import CharacterVoiceConfig, ProviderSpec, Segment
from core.tts_cache import TTSCache
from core.tts_pipeline import TTSPipeline, VoiceCloneConsentRequiredError
from providers.tts.mock_tts import MockTTSProvider


class _CountingMockTTS(MockTTSProvider):
    def __init__(self) -> None:
        spec = ProviderSpec(id="mock_tts", name="Mock TTS", kind="tts", adapter="", implemented=True)
        super().__init__(spec=spec)
        self.synth_calls = 0

    def synthesize(self, text, voice_id, options):
        self.synth_calls += 1
        return super().synthesize(text, voice_id, options)


def test_tts_cache_hits_on_identical_inputs(tmp_path: Path) -> None:
    provider = _CountingMockTTS()
    cache = TTSCache(tmp_path / "cache")
    engine = AudioEngine("ffmpeg_not_required_for_wav_fallback")
    pipeline = TTSPipeline(cache=cache, audio_engine=engine, speed_min=0.85, speed_max=1.35)

    vcfg = CharacterVoiceConfig(speaker_id="NV1", display_name="NV1", provider_id="mock_tts", voice_id="mock_vi_female_1")
    seg1 = Segment(index=1, start_ms=0, end_ms=3000, source_text="Xin chào", translated_text="Xin chào")
    seg2 = Segment(index=2, start_ms=3000, end_ms=6000, source_text="Xin chào", translated_text="Xin chào")

    pipeline.synthesize_segment(provider, seg1, vcfg, tmp_path / "out")
    pipeline.synthesize_segment(provider, seg2, vcfg, tmp_path / "out")

    assert provider.synth_calls == 1
    assert Path(seg1.tts_audio_path).exists()
    assert Path(seg2.tts_audio_path).exists()


def test_tts_duration_warning_and_merged_export(tmp_path: Path) -> None:
    provider = _CountingMockTTS()
    cache = TTSCache(tmp_path / "cache")
    engine = AudioEngine("ffmpeg_not_required_for_wav_fallback")
    pipeline = TTSPipeline(cache=cache, audio_engine=engine, speed_min=0.85, speed_max=1.35)

    vcfg = CharacterVoiceConfig(speaker_id="NV1", display_name="NV1", provider_id="mock_tts", voice_id="mock_vi_male_1")
    # Câu rất dài nhưng khung thời gian chỉ 600ms -> phải cảnh báo quá dài
    long_text = "Đây là một câu thoại rất dài để kiểm tra cơ chế tăng tốc tối đa và cảnh báo vượt khung thời gian."
    segments = [
        Segment(index=1, start_ms=0, end_ms=600, source_text=long_text, translated_text=long_text),
        Segment(index=2, start_ms=1000, end_ms=3500, source_text="Ngắn thôi.", translated_text="Ngắn thôi."),
    ]
    merged_out = tmp_path / "merged.wav"
    _, merged = pipeline.synthesize_batch(
        provider_resolver=lambda _pid: provider,
        segments=segments,
        voice_map={"NV1": vcfg},
        default_voice=vcfg,
        output_dir=tmp_path / "lines",
        merged_output_path=merged_out,
    )

    assert segments[0].duration_warning != ""
    assert segments[0].tts_speed_applied == pytest.approx(1.35, rel=0.05)
    assert merged is not None and merged.exists()
    assert engine.get_duration_ms(merged) > 0


def test_tts_voice_clone_requires_consent(tmp_path: Path) -> None:
    provider = _CountingMockTTS()
    cache = TTSCache(tmp_path / "cache")
    engine = AudioEngine("ffmpeg_not_required_for_wav_fallback")
    pipeline = TTSPipeline(cache=cache, audio_engine=engine)

    vcfg = CharacterVoiceConfig(
        speaker_id="NV1",
        display_name="NV1",
        provider_id="mock_tts",
        voice_id="mock_vi_male_1",
        extra_options={"clone_reference_path": "sample_voice.wav"},
    )
    seg = Segment(index=1, start_ms=0, end_ms=3000, source_text="Test clone", translated_text="Test clone")

    with pytest.raises(VoiceCloneConsentRequiredError):
        pipeline.synthesize_segment(provider, seg, vcfg, tmp_path / "out", clone_consent_confirmed=False)

    # Khi đã xác nhận thì chạy bình thường
    pipeline.synthesize_segment(provider, seg, vcfg, tmp_path / "out", clone_consent_confirmed=True)
    assert Path(seg.tts_audio_path).exists()


def test_gpu_manager_loads_only_one_model_at_a_time() -> None:
    mgr = GPUManager(compute_mode="gpu", vram_limit_gb=4.0)
    unloaded: list[str] = []

    m1 = mgr.acquire("model_a", loader=lambda dev: f"A@{dev}", unloader=lambda m: unloaded.append(m))
    assert m1 == "A@gpu"
    assert mgr.active_gpu_model_id == "model_a"

    m2 = mgr.acquire("model_b", loader=lambda dev: f"B@{dev}", unloader=lambda m: unloaded.append(m))
    assert m2 == "B@gpu"
    assert mgr.active_gpu_model_id == "model_b"
    assert unloaded == ["A@gpu"]

    # Chuyển sang chế độ CPU phải giải phóng GPU hiện tại
    mgr.set_compute_mode("cpu")
    assert mgr.active_gpu_model_id is None
    assert unloaded == ["A@gpu", "B@gpu"]
    m3 = mgr.acquire("model_c", loader=lambda dev: f"C@{dev}")
    assert m3 == "C@cpu"
