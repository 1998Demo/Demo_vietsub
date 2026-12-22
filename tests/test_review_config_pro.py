from __future__ import annotations

import os
import subprocess
from pathlib import Path

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.models import Segment
from core.review_studio import (
    ASPECT_RATIOS,
    BUILD_MODES,
    CONTENT_GENRES,
    PROMPT_VARIABLES,
    REVIEW_STYLE_LIBRARY,
    PromptTemplate,
    PromptTemplateManager,
    ReviewProConfig,
    ReviewProCoordinator,
    build_pro_export_filters,
    detect_video_scenes,
    estimate_tokens,
)
from core.secret_store import SecretStore
from core.subprocess_utils import no_window_kwargs
from providers.registry import ProviderRegistry


def test_styles_genres_build_modes_and_config_roundtrip():
    assert len(BUILD_MODES) == 4
    assert len(CONTENT_GENRES) >= 24
    assert len(REVIEW_STYLE_LIBRARY) == 21
    # Every style has a distinct ID and distinct prompt directive
    ids = {s.id for s in REVIEW_STYLE_LIBRARY}
    directives = {s.prompt_directive for s in REVIEW_STYLE_LIBRARY}
    assert len(ids) == 21
    assert len(directives) == 21
    assert "demo98_review" in ids

    cfg = ReviewProConfig()
    assert cfg.build_mode == "cumulative_segments"
    w_normal = cfg.estimate_word_count()
    cfg.voice.speed = 1.5
    assert cfg.estimate_word_count() > w_normal

    rt = ReviewProConfig.from_dict(cfg.to_dict())
    assert rt == cfg


def test_prompt_template_manager_crud_and_10_variables(tmp_path: Path):
    mgr = PromptTemplateManager(data_dir=tmp_path / "prompts")
    assert len(mgr.list_templates()) >= 3
    assert len(PROMPT_VARIABLES) == 10

    tpl = mgr.save_template(
        PromptTemplate(
            id="my_test",
            name="Test Template",
            content=" ".join(PROMPT_VARIABLES),
        )
    )
    rendered = tpl.render(
        {
            "ten_phim": "PhimA",
            "ten_kenh": "Demo98",
            "so_tap": "Tập 1",
            "the_loai": "Tổng tài",
            "nhan_vat": "NV1",
            "noi_dung": "Cốt truyện",
            "ngon_ngu": "Tiếng Việt",
            "van_phong": "Hài hước",
            "thoi_luong": "3 phút",
            "toc_do_doc": "1.2x",
        }
    )
    for var in PROMPT_VARIABLES:
        assert var not in rendered
    assert "PhimA" in rendered and "Demo98" in rendered

    dup = mgr.duplicate_template("my_test")
    assert dup is not None
    assert mgr.toggle_favorite(dup.id) is True

    exp = mgr.export_json(tmp_path / "exported.json")
    assert exp.is_file()
    assert mgr.delete_template(dup.id) is True
    assert mgr.import_json(exp) >= 4


def test_smart_scene_detection_chunked_cache_and_export_filters(tmp_path: Path):
    ae = AudioEngine()
    ff = ae._resolve_ffmpeg()
    assert ff
    vid = tmp_path / "test_scenes.mp4"
    proc = subprocess.run(
        [
            ff, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", "color=c=0x111113:s=320x180:d=3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            str(vid),
        ],
        capture_output=True,
        text=True,
        check=False,
        **no_window_kwargs(),
    )
    assert proc.returncode == 0
    scenes = detect_video_scenes(vid, ae, sensitivity=35, min_scene_sec=1.0, max_scene_sec=2.0)
    assert len(scenes) >= 1

    # Chunked analysis with cache hit on second run
    coord = ReviewProCoordinator(data_dir=tmp_path / "rev_data")
    segs = [
        Segment(index=1, start_ms=0, end_ms=5000, speaker_id="NV1", source_text="A", translated_text="Cảnh mở đầu"),
        Segment(index=2, start_ms=130_000, end_ms=135_000, speaker_id="NV2", source_text="B", translated_text="Cảnh cao trào"),
    ]
    cfg = ReviewProConfig(chunk_minutes=2, parallel_enabled=True, max_concurrent_tasks=2)
    calls = 0

    def _fake_ai(idx: int, chunk_segs: list[Segment], prev: str) -> dict:
        nonlocal calls
        calls += 1
        return {"idx": idx, "summary": f"chunk-{idx}", "tokens": estimate_tokens(chunk_segs[0].translated_text)}

    res1 = coord.run_chunked_analysis("proj_demo", segs, cfg, _fake_ai)
    assert len(res1) == 2 and calls == 2
    res2 = coord.run_chunked_analysis("proj_demo", segs, cfg, _fake_ai)
    assert len(res2) == 2 and calls == 2  # 100% cache hit

    # Export filter chain for all aspect ratios & motion smooth modes
    for ar, _ in ASPECT_RATIOS:
        c = ReviewProConfig(aspect_ratio=ar, export_fps=60, motion_smooth="cfr_standard")
        vf, extra = build_pro_export_filters(c, resolution_h=1080)
        assert any("fps=60" in f for f in vf)
        assert "-vsync" in extra


def test_review_config_pro_dialog_ui_and_cancel_restore():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.dialogs.review_config_pro_dialog import ReviewConfigProDialog
    from ui.theme import get_theme_manager

    app = QApplication.instance() or QApplication([])
    cfg_mgr = ConfigManager()
    reg = ProviderRegistry(cfg_mgr, SecretStore(), GPUManager())

    orig = ReviewProConfig(build_mode="cumulative_segments", style_id="demo98_review", export_fps=60)
    get_theme_manager().set_theme("dark")
    dlg = ReviewConfigProDialog(reg, orig)
    try:
        assert len(dlg._build_mode_cards) == 4
        assert len(dlg._style_cards) == 21
        dlg._select_build_mode("smart_cut")
        dlg._select_style("cinematic")
        # Cancel restores original snapshot
        dlg._cancel_restore()
        assert dlg._cfg.build_mode == "cumulative_segments"
        assert dlg._cfg.style_id == "demo98_review"
    finally:
        dlg.close()
        app.processEvents()
