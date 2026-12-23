from __future__ import annotations

import json
import math
import os
import struct
import subprocess
import wave
from pathlib import Path

from core.job_manager import JOB_SUBDIRS, JobManager
from core.project_isolation import validate_audio_signal
from core.subprocess_utils import no_window_kwargs
from core.uvr_engine import (
    Demo98AudioSeparator,
    SeparationOptions,
    mix_dub_with_separated_tracks,
)


def _make_wav(path: Path, freq_hz: float, dur_sec: float, amp: float = 0.45, sr: int = 44100) -> Path:
    n = int(sr * dur_sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(n):
            v = int(32767 * amp * math.sin(2.0 * math.pi * freq_hz * (i / sr)))
            frames.extend(struct.pack("<hh", v, v))
        wf.writeframes(bytes(frames))
    return path


def _make_video(path: Path, color: str, dur_sec: float = 1.6, freq_hz: float = 280.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=24:d={dur_sec}",
        "-f", "lavfi", "-i", f"sine=frequency={freq_hz}:duration={dur_sec}",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-shortest", str(path),
    ]
    p = subprocess.run(cmd, capture_output=True, timeout=20, **no_window_kwargs())
    assert p.returncode == 0
    return path


def test_1_job_manager_uuid_isolation_and_manifest(tmp_path: Path):
    """Kiểm tra cấu trúc workspace/jobs/{job_id}/ (11 thư mục con + manifest.json) và cô lập 2 video trùng tên."""
    jm = JobManager(workspace_root=tmp_path / "workspace")
    v1 = _make_video(tmp_path / "a" / "phim.mp4", "0x111122", 1.2, 220.0)
    v2 = _make_video(tmp_path / "b" / "phim.mp4", "0x440011", 1.5, 440.0)

    j1 = jm.create_job(v1, always_fresh=True)
    j2 = jm.create_job(v2, always_fresh=True)

    assert j1.job_id != j2.job_id
    assert j1.manifest.fingerprint != j2.manifest.fingerprint
    for sub in JOB_SUBDIRS:
        assert (j1.root_dir / sub).is_dir()
    assert j1.manifest_path.is_file()

    j1.set_stage("uvr_separation", "done", "UVR-MDX-NET-Inst_HQ_3.onnx")
    mf_data = json.loads(j1.manifest_path.read_text(encoding="utf-8"))
    assert mf_data["stages"]["uvr_separation"] == "done"
    assert mf_data["has_audio"] is True

    # Kiểm tra dọn file tạm giữ lại output/ & manifest.json
    (j1.output_dir / "final.mp4").write_bytes(b"ok")
    j1.cleanup_temp_dirs()
    assert (j1.output_dir / "final.mp4").is_file()
    assert j1.manifest_path.is_file()


def test_2_uvr_catalog_and_real_mdx_onnx_separation_and_mix(tmp_path: Path):
    """Chạy inference UVR MDX-Net ONNX THẬT trên video mẫu + phối trộn Auto Ducking -16 LUFS."""
    models_root = Path("models")
    sep = Demo98AudioSeparator(models_root=models_root)
    statuses = sep.catalog.list_statuses(verify_init=False)
    ready_names = [s.entry.name for s in statuses if s.status == "ready"]
    assert "UVR-MDX-NET-Inst_HQ_3.onnx" in ready_names

    vid = _make_video(tmp_path / "sample_uvr.mp4", "0x181822", dur_sec=1.5, freq_hz=300.0)
    out_dir = tmp_path / "separated"
    res = sep.separate(
        media_path=vid,
        out_dir=out_dir,
        options=SeparationOptions(mode="ultra_fast", denoise_ai=True),
    )

    assert res.model_used == "UVR-MDX-NET-Inst_HQ_3.onnx"
    assert res.original_audio.is_file()
    assert res.vocals_wav.is_file()
    assert res.background_wav.is_file()
    assert res.clean_vocals_wav.is_file()
    assert abs(res.duration_sec - 1.5) < 0.15

    # Trộn giọng lồng Việt + track nền đã tách (Auto Ducking + -16 LUFS + Limiter)
    vi_dub = _make_wav(tmp_path / "dubbed_vi.wav", 420.0, 1.5, amp=0.5)
    final_mix = mix_dub_with_separated_tracks(
        dub_vi_wav=vi_dub,
        background_wav=res.background_wav,
        output_wav=tmp_path / "final_mix.wav",
        vi_voice_pct=100,
        orig_voice_pct=0,
        background_pct=35,
        ducking_enabled=True,
        normalize_lufs=True,
    )
    chk = validate_audio_signal(final_mix)
    assert chk.valid is True and chk.rms_db > -35.0


def test_3_ai_audio_separator_panel_ui_and_model_manager():
    """Kiểm tra giao diện AIAudioSeparatorPanel & UVRModelManagerDialog (offscreen)."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PySide6.QtWidgets import QApplication
    from ui.widgets.ai_audio_separator_panel import AIAudioSeparatorPanel, UVRModelManagerDialog

    app = QApplication.instance() or QApplication([])
    panel = AIAudioSeparatorPanel(models_root=Path("models"))
    panel.show()
    app.processEvents()
    try:
        opts = panel.current_options(preview_sec=15.0)
        assert opts.preview_duration_sec == 15.0
        assert opts.auto_separate_vocals is True
        assert opts.normalize_lufs is True

        dlg = UVRModelManagerDialog(panel.separator)
        assert dlg.table.rowCount() >= 5
        dlg.close()
    finally:
        panel.close()
        app.processEvents()
