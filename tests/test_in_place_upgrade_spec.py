from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.auto_pipeline import PIPELINE_STAGES, AutoPipelineJob
from core.text_engine.animation import slice_unicode_typewriter, split_unicode_graphemes
from core.video_export_service import ExportOptions, VideoExportService
from ui.widgets.ai_processing_card import AIProcessingCard
from ui.widgets.cue_inspector_card import CueInspectorCard
from ui.widgets.studio_tool_rail import DMTextEffectQuickPanel, StudioToolRail


def _ensure_app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app  # type: ignore[return-value]


def test_case1_four_stages_no_project_save_and_no_auto_render() -> None:
    """§8.1: 4 bước đúng thứ tự Tách phụ đề -> Dịch -> Lồng tiếng -> Render, bỏ Lưu dự án, không tự render."""
    codes = [c for c, _ in PIPELINE_STAGES]
    assert codes == ["extract_sub", "translate", "dubbing", "render"]
    assert "save_project" not in codes

    job = AutoPipelineJob()
    assert job.project_id == 0
    assert job.render_video is False


def test_case2_left_rail_exactly_4_exclusive_items() -> None:
    """§8.2 & §4: Thanh công cụ trái chỉ có đúng 4 mục (Bộ lọc, Text, Che sub, Lớp phủ) và chỉ chọn 1 mục."""
    _ensure_app()
    rail = StudioToolRail()
    assert list(rail._buttons.keys()) == ["filter", "text", "sub_mask", "overlay"]
    for key in ("filter", "text", "sub_mask", "overlay"):
        rail.toggle_tool(key)
        checked = [k for k, b in rail._buttons.items() if b.isChecked()]
        assert checked == [key]
    rail.toggle_tool("overlay")
    assert all(not b.isChecked() for b in rail._buttons.values())


def test_case3_vietnamese_unicode_typewriter_and_neon_preset() -> None:
    """§8.3: Nhập 'Tôi đã trở về.', Neon + Đánh máy không tách rời dấu tiếng Việt."""
    _ensure_app()
    sample = "Tôi đã trở về."
    clusters = split_unicode_graphemes(sample)
    assert "".join(clusters) == sample
    assert "đ" in clusters and "ã" in clusters and "ở" in clusters and "ề" in clusters
    half = slice_unicode_typewriter(sample, 0.5)
    assert sample.startswith(half) and len(half) > 0

    panel = DMTextEffectQuickPanel(text_studio_panel=None)
    applied: list[dict] = []
    panel.effect_applied.connect(applied.append)
    panel.edt_text.setText(sample)
    panel._select_preset("neon")
    idx_tw = panel.cmb_anim.findData("typewriter")
    assert idx_tw >= 0
    panel.cmb_anim.setCurrentIndex(idx_tw)
    panel.btn_apply.click()
    assert applied[-1]["text"] == sample
    assert applied[-1]["preset"] == "neon"
    assert applied[-1]["animation"] == "typewriter"


def test_case5_cue_inspector_content_version_guard() -> None:
    """§8.5: Sửa lời đánh dấu dirty + tăng content_version để kết quả TTS cũ không ghi đè bản mới."""
    _ensure_app()
    card = CueInspectorCard()
    edits: list[tuple[int, str, int, bool]] = []
    card.text_edited.connect(lambda r, t, v, s: edits.append((r, t, v, s)))

    card.load_cue(
        row_idx=0,
        total_rows=5,
        cue_id="cue_001",
        start_ms=1000,
        end_ms=3000,
        text="Xin chào.",
        content_version=1,
    )
    v_before = card.current_content_version
    card.txt_speech.setPlainText("Tôi đã trở về.")
    assert card.current_content_version == v_before + 1
    assert "Cần tạo lại" in card.lbl_dirty_badge.text()
    assert edits and edits[-1][1] == "Tôi đã trở về."
    assert edits[-1][2] == card.current_content_version


def test_case6_ai_card_ready_for_editing_keeps_render_pending() -> None:
    """§8.6 & §5: Sau TTS hiển thị Sẵn sàng chỉnh sửa, giữ bước Render chờ xác nhận."""
    _ensure_app()
    card = AIProcessingCard()
    card.start_pipeline(total_cues=12)
    card.mark_ready_for_editing(total_cues=12)
    assert card._step_states["stt"] == "done"
    assert card._step_states["translate"] == "done"
    assert card._step_states["tts"] == "done"
    assert card._step_states["render"] == "pending"
    assert "Sẵn sàng chỉnh sửa" in card.lbl_eta.text()


def test_case7_export_preflight_and_real_ffmpeg_portrait_landscape(tmp_path: Path) -> None:
    """§8.7 & §7: Tính pixel chính xác 1080x1920 / 1920x1080, chặn ghi đè file gốc, xuất thật bằng FFmpeg & kiểm FFprobe."""
    assert VideoExportService.resolve_output_pixels("1080p", "9:16") == (1080, 1920)
    assert VideoExportService.resolve_output_pixels("1080p", "16:9") == (1920, 1080)

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        pytest.skip("FFmpeg/FFprobe không có sẵn trên PATH")

    src_mp4 = tmp_path / "source_clip.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-f", "lavfi", "-i", "color=c=black:s=640x360:d=1.0",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
            str(src_mp4),
        ],
        check=True,
        capture_output=True,
    )

    # Chặn ghi đè video nguồn
    ok_same, errs_same, _ = VideoExportService.preflight_validate(
        ExportOptions(input_video=src_mp4, output_path=src_mp4)
    )
    assert ok_same is False
    assert any("ghi đè" in e.lower() for e in errs_same)

    svc = VideoExportService(ffmpeg_path=ffmpeg, ffprobe_path=ffprobe)
    for tag, res in (("portrait", "1080x1920"), ("landscape", "1920x1080")):
        out_mp4 = tmp_path / f"out_{tag}.mp4"
        ok_pf, errs_pf, _ = VideoExportService.preflight_validate(
            ExportOptions(input_video=src_mp4, output_path=out_mp4, resolution=res)
        )
        assert ok_pf is True and not errs_pf
        rep = svc.export_video(
            ExportOptions(
                input_video=src_mp4,
                output_path=out_mp4,
                resolution=res,
                use_gpu=False,
                hardsub=False,
            )
        )
        assert rep.ok is True, f"Export {tag} failed: {rep.error}"
        assert rep.has_video and rep.has_audio
        exp_w, exp_h = map(int, res.split("x"))
        assert (rep.width, rep.height) == (exp_w, exp_h)
        assert abs(rep.duration_delta_sec) <= 0.25
