from __future__ import annotations

import os
import subprocess
from pathlib import Path

from core.audio_engine import AudioEngine
from core.review_pipeline import ReviewPhimPipeline, ReviewRenderOptions, ReviewScene, ReviewScript
from core.subprocess_utils import no_window_kwargs
from ui.icons import get_icon_manager


def test_all_video_editor_and_timeline_lucide_icons_exist():
    mgr = get_icon_manager()
    mgr.ensure_local_svg_assets()
    required = [
        "play", "pause", "skip_back", "skip_forward", "rotate_ccw_5", "rotate_cw_5",
        "step_back", "step_forward", "repeat", "maximize", "minimize",
        "undo_2", "redo_2", "scissors", "copy", "trash_2", "combine", "group",
        "ungroup", "close_gaps", "audio_lines", "volume_x", "volume_2", "magnet",
        "lock", "lock_open", "eye_off", "eye", "video", "music", "type",
        "zoom_in", "zoom_out", "scan", "flip_horizontal", "flip_vertical",
        "gauge", "mic", "rotate_ccw", "settings_2", "folder_open",
        "monitor_play", "clapperboard", "speech", "save",
    ]
    for name in required:
        assert mgr.has_icon(name), f"Missing Lucide icon: {name}"


def test_centered_transport_bar_and_independent_audio_controls():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import HVSubMainWindow

    app = QApplication.instance() or QApplication([])
    win = HVSubMainWindow()
    try:
        rv = win.review_view
        vp = rv.video_player

        # Play/Pause circular button 38x38 inside centered transport bar
        assert vp.btn_play.width() == 38 and vp.btn_play.height() == 38
        for attr in ("btn_to_start", "btn_back5", "btn_step_back", "btn_play", "btn_step_fwd", "btn_fwd5", "btn_to_end", "btn_repeat"):
            assert hasattr(vp, attr)

        # Default levels: Giọng Review 120%, Âm thanh gốc 20%, Auto Ducking False
        assert rv.voice_speed_slider.value() == 120
        assert rv.orig_audio_slider.value() == 20
        assert rv.chk_auto_ducking.isChecked() is False

        # Independent control check across 0%, 20%, 100%, 120%, 200%
        for lvl in (0, 20, 100, 200):
            rv.orig_audio_slider.setValue(lvl)
            assert rv.sp_orig_pct.value() == lvl
            assert rv.voice_speed_slider.value() == 120  # untouched

        for lvl in (0, 100, 120, 200):
            rv.voice_speed_slider.setValue(lvl)
            assert rv.sp_voice_pct.value() == lvl
            assert rv.orig_audio_slider.value() == 200  # untouched

        # Mute/unmute restores previous volume independently
        rv.orig_audio_slider.setValue(20)
        rv.btn_orig_mute.setChecked(True)
        assert rv.orig_audio_slider.value() == 0
        rv.btn_orig_mute.setChecked(False)
        assert rv.orig_audio_slider.value() == 20

        rv.voice_speed_slider.setValue(120)
        rv.btn_voice_mute.setChecked(True)
        assert rv.voice_speed_slider.value() == 0
        rv.btn_voice_mute.setChecked(False)
        assert rv.voice_speed_slider.value() == 120

        # Auto Ducking defaults & build_render_options
        rv.chk_auto_ducking.setChecked(True)
        opts = rv.build_render_options()
        assert opts.orig_audio_pct == 20
        assert opts.voice_speed_pct == 120
        assert opts.auto_ducking is True
        assert opts.ducking_reduction_pct == 70
        assert opts.ducking_attack_ms == 150
        assert opts.ducking_release_ms == 500
    finally:
        win.close()
        app.processEvents()


def test_real_ffmpeg_export_with_original_audio_levels_and_no_voice(tmp_path: Path):
    ae = AudioEngine()
    ff = ae._resolve_ffmpeg()
    assert ff
    src_mp4 = tmp_path / "src.mp4"
    proc = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x111113:s=320x180:d=3",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=24000:duration=3",
            "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-shortest", str(src_mp4),
        ],
        capture_output=True,
        text=True,
        check=False,
        **no_window_kwargs(),
    )
    assert proc.returncode == 0

    pipe = ReviewPhimPipeline(ae)
    script = ReviewScript(
        title="Test",
        hook="Hook",
        style="demo98_review",
        scenes=[ReviewScene(index=1, start_ms=0, end_ms=2200, beat_title="Cảnh 1", narration="Test")],
    )
    for orig_pct in (0, 20, 200):
        out_mp4 = tmp_path / f"out_{orig_pct}.mp4"
        res = pipe.render_review_video(
            src_mp4,
            script,
            out_mp4,
            render_options=ReviewRenderOptions(orig_audio_pct=orig_pct, fps=30, resolution="original"),
        )
        assert res.is_file() and res.stat().st_size > 1000
