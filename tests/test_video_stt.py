from __future__ import annotations

import struct
import wave
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.audio_engine import AudioEngine
from core.gpu_manager import GPUManager
from core.subtitle_io import load_subtitle
from core.task_queue import TaskCancelledError, TaskControl
from core.video_stt import VideoSRTExtractor


def _write_test_wav(path: Path, duration_sec: float = 1.0, sample_rate: int = 16000) -> Path:
    n = int(sample_rate * duration_sec)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack(f"<{n}h", *([0] * n)))
    return path


def test_video_stt_lists_downloaded_whisper_models_first(tmp_path: Path) -> None:
    local_dir = tmp_path / "models" / "stt_whisper" / "whisper-large-v3-turbo"
    local_dir.mkdir(parents=True)
    (local_dir / "model.bin").write_bytes(b"fake")

    ext = VideoSRTExtractor(AudioEngine(), GPUManager(), models_root=tmp_path / "models")
    models = ext.list_available_whisper_models()
    assert models[0][0].startswith("[Đã tải] whisper-large-v3-turbo")
    assert Path(models[0][1]) == local_dir


def test_video_stt_transcribes_real_ffmpeg_audio_to_srt(tmp_path: Path) -> None:
    class _FakeWhisperModel:
        def __init__(self, model_ref: str, device: str, compute_type: str) -> None:
            self.model_ref = model_ref
            self.device = device
            self.compute_type = compute_type

        def transcribe(self, wav_path: str, language=None, vad_filter=True, beam_size=5):
            assert Path(wav_path).exists()
            segs = [
                SimpleNamespace(start=0.2, end=1.5, text="Xin chào từ video."),
                SimpleNamespace(start=1.8, end=3.1, text="Đây là dòng phụ đề thứ hai."),
            ]
            return iter(segs), SimpleNamespace(language="vi")

    sample_wav = _write_test_wav(tmp_path / "clip.wav", duration_sec=2.0)
    out_srt = tmp_path / "clip.srt"

    ext = VideoSRTExtractor(AudioEngine(), GPUManager(compute_mode="cpu"), whisper_model_cls=_FakeWhisperModel)
    result = ext.transcribe_to_srt(sample_wav, out_srt, model_ref="small", language="vi")

    assert result.exists()
    doc = load_subtitle(result)
    assert len(doc.segments) == 2
    assert doc.segments[0].start_ms == 200
    assert doc.segments[0].end_ms == 1500
    assert doc.segments[0].source_text == "Xin chào từ video."
    assert doc.segments[1].source_text == "Đây là dòng phụ đề thứ hai."


def test_video_stt_respects_cancel(tmp_path: Path) -> None:
    sample_wav = _write_test_wav(tmp_path / "clip.wav", duration_sec=0.5)
    ext = VideoSRTExtractor(AudioEngine(), GPUManager(compute_mode="cpu"))
    ctrl = TaskControl()
    ctrl.cancel()
    with pytest.raises(TaskCancelledError):
        ext.transcribe_to_srt(sample_wav, tmp_path / "out.srt", control=ctrl)
