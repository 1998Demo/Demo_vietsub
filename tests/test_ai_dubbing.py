from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.dubbing import (
    CastingPreset,
    DubAudioParams,
    DubExportOptions,
    DubExporter,
    DubMixConfig,
    SmartDubbingEngine,
    VocalSeparatorAndMixer,
    VoiceLibraryManager,
    get_audio_sep_model_status,
    get_diarization_model_status,
)
from core.gpu_manager import GPUManager
from core.models import CharacterVoiceConfig, ProviderSpec, Segment, SynthesisOptions
from core.secret_store import SecretStore
from core.subprocess_utils import no_window_kwargs
from core.tts_cache import TTSCache
from providers.registry import ProviderRegistry
from providers.tts.mock_tts import MockTTSProvider


def _make_sample_video(audio_engine: AudioEngine, out_mp4: Path, duration_s: float = 2.0) -> Path:
    ff = audio_engine._resolve_ffmpeg()
    assert ff, "FFmpeg is required for dubbing tests"
    cmd = [
        ff, "-y",
        "-f", "lavfi", "-i", f"color=c=0x111113:s=320x180:d={duration_s}",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=24000:duration={duration_s}",
        "-ac", "2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
        "-c:a", "aac", "-shortest",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0, proc.stderr
    return out_mp4


def _make_sample_wav(audio_engine: AudioEngine, out_wav: Path, duration_s: float = 1.2, freq: int = 520) -> Path:
    ff = audio_engine._resolve_ffmpeg()
    assert ff, "FFmpeg is required"
    cmd = [
        ff, "-y",
        "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=24000:duration={duration_s}",
        "-ac", "1", "-c:a", "pcm_s16le",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0, proc.stderr
    return out_wav


def test_model_status_discovery():
    sep = get_audio_sep_model_status()
    diar_ok, diar_msg = get_diarization_model_status()
    assert isinstance(sep, dict) and "htdemucs" in sep and "mdxnet" in sep
    assert isinstance(diar_ok, bool) and isinstance(diar_msg, str) and len(diar_msg) > 0


def test_voice_library_favorites_clone_and_presets(tmp_path: Path):
    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    ae = AudioEngine()
    lib = VoiceLibraryManager(reg, data_dir=tmp_path / "dub_data")

    engines = lib.list_engine_statuses()
    assert len(engines) >= 3
    assert any(e["group"] == "Online" for e in engines)

    voices = lib.list_all_voices()
    assert len(voices) >= 1
    key = voices[0].unique_key
    assert lib.toggle_favorite(key) is True
    assert lib.toggle_favorite(key) is False

    # Clone voice requires explicit consent
    src_wav = _make_sample_wav(ae, tmp_path / "sample.wav", duration_s=1.5)
    with pytest.raises(PermissionError):
        lib.save_custom_voice("TestVoice", src_wav, ae, owner_consent=False)

    saved = lib.save_custom_voice("TestVoice", src_wav, ae, trim_start_sec=0.1, trim_end_sec=1.0, denoise=True, owner_consent=True)
    assert saved.is_custom is True
    assert Path(saved.sample_path).is_file()
    assert any(v.voice_id == saved.voice_id for v in lib.list_custom_voices())
    assert lib.delete_custom_voice(saved.voice_id) is True

    # Casting presets
    preset = CastingPreset(
        name="Phim Cổ Trang",
        mode="multi",
        speaker_voices={
            "NV1": {"provider_id": "mock_tts", "voice_id": "mock_vi_male_1", "speed": 1.0, "pitch": 0.0},
            "NV2": {"provider_id": "mock_tts", "voice_id": "mock_vi_female_1", "speed": 1.0, "pitch": 0.0},
        },
    )
    lib.save_casting_preset(preset)
    presets = lib.list_casting_presets()
    assert any(p.name == "Phim Cổ Trang" for p in presets)
    assert lib.delete_casting_preset("Phim Cổ Trang") is True


class _FlakyMockTTS(MockTTSProvider):
    def __init__(self) -> None:
        super().__init__(ProviderSpec(id="mock_tts", name="Mock TTS", kind="tts", adapter="mock", implemented=True))
        self.fail_once = True

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions):
        if "LOI" in text and self.fail_once:
            self.fail_once = False
            raise RuntimeError("Simulated line failure")
        return super().synthesize(text, voice_id, options)


def test_smart_dubbing_engine_resilient_batch_and_sync_modes(tmp_path: Path):
    ae = AudioEngine()
    cache = TTSCache(tmp_path / "tts_cache")
    engine = SmartDubbingEngine(cache=cache, audio_engine=ae)
    flaky = _FlakyMockTTS()

    segs = [
        Segment(index=1, start_ms=0, end_ms=1000, speaker_id="NV1", source_text="A", translated_text="Xin chào bạn"),
        Segment(index=2, start_ms=1100, end_ms=2100, speaker_id="NV2", source_text="B", translated_text="Câu LOI thử nghiệm"),
        Segment(index=3, start_ms=2200, end_ms=3400, speaker_id="NV1", source_text="C", translated_text="Hẹn gặp lại nhé"),
    ]
    vmap = {
        "NV1": CharacterVoiceConfig(speaker_id="NV1", display_name="NV1", provider_id="mock_tts", voice_id="mock_vi_male_1"),
        "NV2": CharacterVoiceConfig(speaker_id="NV2", display_name="NV2", provider_id="mock_tts", voice_id="mock_vi_female_1"),
    }
    saved_lines: list[int] = []

    stats = engine.synthesize_batch_resilient(
        provider_resolver=lambda _pid: flaky,
        segments=segs,
        voice_map=vmap,
        default_voice=vmap["NV1"],
        params=DubAudioParams(speed=1.05, volume_pct=110, pitch_semitones=1.0, fade_in_ms=15, fade_out_ms=20, sync_mode="auto_fit"),
        output_dir=tmp_path / "lines",
        max_line_retries=0,
        on_line_saved=lambda s: saved_lines.append(s.index),
    )
    assert stats.completed == 2
    assert stats.failed == 1
    assert Path(segs[0].tts_audio_path).is_file()
    assert segs[1].duration_warning.startswith("LỖI:")
    assert Path(segs[2].tts_audio_path).is_file()
    assert len(saved_lines) == 3

    # Retry only failed line
    stats2 = engine.synthesize_batch_resilient(
        provider_resolver=lambda _pid: flaky,
        segments=segs,
        voice_map=vmap,
        default_voice=vmap["NV1"],
        params=DubAudioParams(sync_mode="keep_timing"),
        output_dir=tmp_path / "lines",
        indices=[1],
        max_line_retries=0,
    )
    assert stats2.completed == 1
    assert stats2.failed == 0
    assert Path(segs[1].tts_audio_path).is_file()


def test_vocal_separator_mixer_and_all_export_formats(tmp_path: Path):
    ae = AudioEngine()
    video_mp4 = _make_sample_video(ae, tmp_path / "source.mp4", duration_s=2.0)
    dub_wav = _make_sample_wav(ae, tmp_path / "dub.wav", duration_s=1.8, freq=660)

    mixer = VocalSeparatorAndMixer(audio_engine=ae)
    vocals_wav, bgm_wav, note = mixer.separate_vocals_and_bgm(video_mp4, tmp_path / "sep")
    assert vocals_wav.is_file()
    assert bgm_wav.is_file()
    assert "Nhạc nền" in note

    mix_cfg = DubMixConfig(
        mode="duck_orig",
        orig_voice_pct=30,
        ai_voice_pct=115,
        ducking_pct=65,
    )
    mixed_wav = mixer.mix_final_audio(dub_wav, tmp_path / "mixed.wav", mix_cfg, video_path=video_mp4, normalize=True)
    assert mixed_wav.is_file() and mixed_wav.stat().st_size > 1000

    exporter = DubExporter(audio_engine=ae)
    segs = [
        Segment(index=1, start_ms=0, end_ms=1000, speaker_id="NV1", source_text="Hello", translated_text="Xin chào", tts_audio_path=str(dub_wav)),
    ]

    # Guard against overwriting original video
    with pytest.raises(ValueError):
        exporter.export(mixed_wav, video_mp4, DubExportOptions(export_format="mp4"), video_path=video_mp4)

    out_mp4 = exporter.export(mixed_wav, tmp_path / "out.mp4", DubExportOptions(export_format="mp4"), video_path=video_mp4)
    assert out_mp4.is_file() and out_mp4.stat().st_size > 1000

    out_mkv = exporter.export(mixed_wav, tmp_path / "out.mkv", DubExportOptions(export_format="mkv_multi"), video_path=video_mp4)
    assert out_mkv.is_file() and out_mkv.stat().st_size > 1000

    for fmt, ext in (("wav", ".wav"), ("mp3", ".mp3"), ("aac", ".aac")):
        out_a = exporter.export(mixed_wav, tmp_path / f"out_{fmt}{ext}", DubExportOptions(export_format=fmt))
        assert out_a.is_file() and out_a.stat().st_size > 200

    out_lines = exporter.export(mixed_wav, tmp_path / "exported_lines", DubExportOptions(export_format="lines_folder"), segments=segs)
    assert out_lines.is_dir() and len(list(out_lines.glob("*.wav"))) == 1

    out_srt = exporter.export(mixed_wav, tmp_path / "out.srt", DubExportOptions(export_format="srt"), segments=segs)
    assert out_srt.is_file() and "Xin chào" in out_srt.read_text(encoding="utf-8")


def test_ai_dubbing_ui_mainwindow_and_themes():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import HVSubMainWindow

    app = QApplication.instance() or QApplication([])
    win = HVSubMainWindow()
    try:
        btn2, icon2, label2, _ = win._nav_buttons[2]
        assert label2 == "Lồng tiếng AI"
        assert icon2 == "dubbing"
        assert btn2.toolTip() == "Lồng tiếng AI"

        win.switch_page(2)
        assert win.stack.currentIndex() == 2
        win.apply_theme("dark")
        win.apply_theme("black_orange")
        win.apply_theme("dark")

        segs = [
            Segment(index=1, start_ms=0, end_ms=1200, speaker_id="NV1", source_text="Hi", translated_text="Chào cậu"),
            Segment(index=2, start_ms=1300, end_ms=2600, speaker_id="NV2", source_text="Hey", translated_text="Chào buổi sáng"),
        ]
        win.current_segments = segs
        win.sync_translate_to_dubbing()
        assert win.tts_view.table.rowCount() == 2
        assert win.tts_view.table.columnCount() == 11
    finally:
        win.close()
        app.processEvents()
