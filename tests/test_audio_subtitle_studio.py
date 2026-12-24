from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_engine import AudioEngine
from core.audio_studio_service import (
    BUILTIN_VOICE_PRESETS,
    VoicePresetManager,
    VoiceStudioPreset,
    analyze_voice_sample,
    compute_text_stats,
    export_processed_audio_ffmpeg,
    normalize_vietnamese_tts_text,
    run_audio_ai_benchmark,
    validate_tts_audio_file,
)
from core.models import Segment
from core.subprocess_utils import no_window_kwargs
from core.video_stt import VideoSRTExtractor
from providers.registry import ProviderRegistry
from providers.tts.mock_tts import MockTTSProvider


def _ffmpeg_bin() -> str:
    ae = AudioEngine()
    return str(ae._resolve_ffmpeg() or "ffmpeg")


def _make_sine_wav(path: Path, duration_sec: float = 7.0, freq: int = 240, volume: float = 2.0) -> Path:
    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency={freq}:duration={duration_sec}:sample_rate=16000",
        "-af",
        f"volume={volume}",
        "-c:a",
        "pcm_s16le",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0 and path.is_file(), proc.stderr
    return path


def _make_silent_wav(path: Path, duration_sec: float = 3.0) -> Path:
    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"anullsrc=r=16000:cl=mono",
        "-t",
        str(duration_sec),
        "-c:a",
        "pcm_s16le",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0 and path.is_file(), proc.stderr
    return path


def _make_sample_mp4(path: Path, duration_sec: float = 6.5) -> Path:
    cmd = [
        _ffmpeg_bin(),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c=#171320:s=320x180:d={duration_sec}:r=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=300:duration={duration_sec}:sample_rate=44100",
        "-af",
        "volume=0.25",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert proc.returncode == 0 and path.is_file(), proc.stderr
    return path


def test_voice_preset_manager_12_presets_and_persistence(tmp_path: Path) -> None:
    preset_file = tmp_path / "voice_presets.json"
    mgr = VoicePresetManager(preset_file)
    presets = mgr.list_presets()
    assert len(presets) == 12
    assert len(BUILTIN_VOICE_PRESETS) == 12

    review = mgr.get("movie_review")
    story = mgr.get("storytelling")
    assert review is not None and story is not None
    assert review.speed > story.speed
    assert review.pause_ms < story.pause_ms

    custom = VoiceStudioPreset(
        id="my_custom_v1",
        name="Giọng Review Riêng",
        speed=1.18,
        pitch_semitones=0.6,
        volume_db=1.2,
        pause_ms=170,
        emotion="energetic",
        is_default=True,
        is_builtin=False,
    )
    mgr.save_custom_preset(custom)
    dup = mgr.duplicate("my_custom_v1")
    assert dup is not None and "(Bản sao)" in dup.name

    mgr2 = VoicePresetManager(preset_file)
    assert mgr2.get("my_custom_v1") is not None
    assert mgr2.get("my_custom_v1").speed == pytest.approx(1.18)
    assert len(mgr2.list_presets()) == 14

    mgr2.reset_defaults()
    assert mgr2.get("natural") is not None
    assert mgr2.get("my_custom_v1") is not None  # custom user presets preserved


def test_vietnamese_text_normalizer_and_stats() -> None:
    raw = "Ngày 05/09/2026, giá giảm 25% còn 150.000đ ($6). Liên hệ 0912345678 hoặc Demo98."
    out = normalize_vietnamese_tts_text(raw, pronunciation_dict={"Demo98": "Đê mô chín tám"})
    assert "ngày 5 tháng 9 năm 2026" in out
    assert "25 phần trăm" in out
    assert "150.000 đồng" in out
    assert "6 đô la" in out
    assert "0 9 1 2 3 4 5 6 7 8" in out
    assert "Đê mô chín tám" in out

    stats = compute_text_stats(out, speed=1.0)
    assert stats["chars"] > 40
    assert stats["words"] >= 15
    assert stats["sentences"] >= 2
    assert stats["est_duration_sec"] > 0.0


def test_analyze_voice_sample_good_silent_and_video(tmp_path: Path) -> None:
    ae = AudioEngine()

    good_wav = _make_sine_wav(tmp_path / "good_voice.wav", duration_sec=7.0, volume=2.0)
    res_good = analyze_voice_sample(good_wav, audio_engine=ae, work_dir=tmp_path / "work")
    assert res_good.quality_code == "good"
    assert res_good.quality_label == "Chất lượng tốt"
    assert res_good.speech_duration_sec >= 6.0
    assert Path(res_good.extracted_wav_path).is_file()

    silent_wav = _make_silent_wav(tmp_path / "silent.wav", duration_sec=3.0)
    res_sil = analyze_voice_sample(silent_wav, audio_engine=ae, work_dir=tmp_path / "work")
    assert res_sil.quality_code == "insufficient"
    assert res_sil.quality_label == "Không đủ dữ liệu"

    sample_mp4 = _make_sample_mp4(tmp_path / "clip.mp4", duration_sec=6.5)
    res_vid = analyze_voice_sample(sample_mp4, audio_engine=ae, work_dir=tmp_path / "work")
    assert res_vid.quality_code in {"good", "usable"}
    assert res_vid.speech_duration_sec >= 5.5
    assert Path(res_vid.extracted_wav_path).suffix == ".wav"


def test_validate_tts_audio_file_strict_checks(tmp_path: Path) -> None:
    ae = AudioEngine()

    missing = validate_tts_audio_file(tmp_path / "does_not_exist.wav", job_id="j1", segment_id=1, audio_engine=ae)
    assert not missing.valid

    empty = tmp_path / "empty.wav"
    empty.write_bytes(b"")
    res_empty = validate_tts_audio_file(empty, job_id="j1", segment_id=2, audio_engine=ae)
    assert not res_empty.valid

    silent = _make_silent_wav(tmp_path / "silent_tts.wav", duration_sec=1.5)
    res_sil = validate_tts_audio_file(silent, job_id="j1", segment_id=3, audio_engine=ae)
    assert not res_sil.valid
    assert "im lặng" in res_sil.reason.lower()

    real_wav = _make_sine_wav(tmp_path / "real_tts.wav", duration_sec=1.2, volume=2.0)
    res_ok = validate_tts_audio_file(real_wav, job_id="j1", segment_id=4, audio_engine=ae)
    assert res_ok.valid
    assert res_ok.job_id == "j1"
    assert res_ok.segment_id == 4
    assert res_ok.duration_sec >= 1.0


def test_export_processed_audio_multi_format_and_non_overwrite(tmp_path: Path) -> None:
    ae = AudioEngine()
    src = _make_sine_wav(tmp_path / "src_audio.wav", duration_sec=2.5, volume=2.0)

    with pytest.raises(ValueError):
        export_processed_audio_ffmpeg(src, src, audio_engine=ae, fmt="wav")

    for fmt in ("wav", "mp3", "flac", "aac", "m4a"):
        out = tmp_path / f"out.{fmt}"
        exported = export_processed_audio_ffmpeg(
            src,
            out,
            audio_engine=ae,
            fmt=fmt,
            sample_rate=48000,
            trim_start_sec=0.2,
            trim_end_sec=2.0,
            fade_in_sec=0.1,
            fade_out_sec=0.1,
            denoise=True,
            normalize_lufs=True,
            speed=1.05,
        )
        assert exported.is_file() and exported.stat().st_size > 1024
        vr = validate_tts_audio_file(exported, audio_engine=ae)
        assert vr.valid, f"Exported {fmt} failed validation: {vr.reason}"


def test_real_audio_ai_benchmark_with_mock_tts() -> None:
    from core.models import ProviderSpec

    ae = AudioEngine()
    spec = ProviderSpec(id="mock_tts", name="Mock TTS", kind="tts", adapter="mock_tts", implemented=True)
    provider = MockTTSProvider(spec)
    voices = provider.list_voices()
    assert voices
    report = run_audio_ai_benchmark(provider, voices[0].id, audio_engine=ae)
    assert report["valid"] is True
    assert report["latency_ms"] >= 0.0
    assert report["audio_duration_sec"] > 0.1
    assert report["rtf"] > 0.0
    assert report["rms_dbfs"] > -50.0
    assert "tai thật" in report["subjective_note"].lower()


def test_sidebar_registry_and_audio_studio_views_offscreen(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from ui.views.audio_studio_views import (
        SpeechToTextStudioView,
        TextToSpeechStudioView,
        VoiceCloneStudioView,
    )
    from ui.widgets.sidebar_nav import SIDEBAR_MENU_REGISTRY

    voice_group = next((item for item in SIDEBAR_MENU_REGISTRY if item.id == "voice_text"), None)
    assert voice_group is not None
    child_keys = [c.id for c in voice_group.children]
    assert child_keys == ["vt_clone", "vt_stt", "vt_tts"]

    from core.config_manager import ConfigManager
    from core.gpu_manager import GPUManager

    class _MemSecrets:
        def __init__(self) -> None:
            self._d: dict[str, str] = {}

        def get_secret(self, k: str) -> str | None:
            return self._d.get(k)

        def set_secret(self, k: str, v: str) -> None:
            self._d[k] = v

        def has_secret(self, k: str) -> bool:
            return bool(self._d.get(k))

    app = QApplication.instance() or QApplication([])
    ae = AudioEngine()
    gpu = GPUManager()
    cfg = ConfigManager(tmp_path / "cfg.json")
    reg = ProviderRegistry(cfg, _MemSecrets(), gpu)

    clone_v = VoiceCloneStudioView(audio_engine=ae)
    assert clone_v.chk_consent.isChecked() is False

    stt_v = SpeechToTextStudioView(video_extractor=VideoSRTExtractor(ae, gpu))
    stt_v.set_segments([Segment(index=1, start_ms=0, end_ms=1500, source_text="Xin chào Việt Nam", speaker_id="NV1")])
    assert stt_v.tbl_res.rowCount() == 1
    assert stt_v.tbl_res.item(0, 5).text() == "Xin chào Việt Nam"

    tts_v = TextToSpeechStudioView(registry=reg, audio_engine=ae)
    assert tts_v.cmb_preset.count() >= 12
    # Verify selecting a preset updates real slider parameters
    idx_review = tts_v.cmb_preset.findData("movie_review")
    idx_story = tts_v.cmb_preset.findData("storytelling")
    assert idx_review >= 0 and idx_story >= 0
    tts_v.cmb_preset.setCurrentIndex(idx_review)
    speed_review = tts_v.sld_speed.value()
    pause_review = tts_v.spn_pause.value()
    tts_v.cmb_preset.setCurrentIndex(idx_story)
    speed_story = tts_v.sld_speed.value()
    pause_story = tts_v.spn_pause.value()
    assert speed_review > speed_story
    assert pause_review < pause_story

    tts_v.edt_text.setPlainText("Giá 50.000đ ngày 01/05/2026")
    tts_v._normalize_editor_text()
    assert "50.000 đồng" in tts_v.edt_text.toPlainText()
    assert "ngày 1 tháng 5 năm 2026" in tts_v.edt_text.toPlainText()
    app.processEvents()
