from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from core.audio_engine import AudioEngine
from core.database import Database
from core.home_dashboard_service import (
    HOME_DESIGN_TOKENS,
    HomeProjectPrefsStore,
    HomeThumbnailService,
    classify_project_media,
    collect_system_metrics,
    format_duration_hms,
)
from core.models import Project
from core.subprocess_utils import no_window_kwargs


def _ffmpeg() -> str:
    return str(AudioEngine()._resolve_ffmpeg() or "ffmpeg")


def _make_test_video(path: Path, size: str = "640x360", duration: float = 5.0) -> Path:
    cmd = [
        _ffmpeg(),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=size={size}:duration={duration}:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=260:duration={duration}:sample_rate=44100",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, check=False, **no_window_kwargs())
    assert p.returncode == 0 and path.is_file(), p.stderr
    return path


def test_thumbnail_service_landscape_vertical_and_hover_frames(tmp_path: Path) -> None:
    svc = HomeThumbnailService(cache_dir=tmp_path / "thumbs")

    # 1. Video ngang 16:9
    vid_h = _make_test_video(tmp_path / "ep01.mp4", size="640x360", duration=5.0)
    thumb_h, meta_h = svc.get_or_create_video_thumbnail(vid_h)
    assert thumb_h is not None and thumb_h.is_file()
    assert meta_h.exists and meta_h.is_vertical is False
    assert meta_h.duration_sec >= 4.5
    assert format_duration_hms(meta_h.duration_sec) == "00:05"

    # Cache hit lần 2 phải trả về đúng file cũ
    thumb_h2, _ = svc.get_or_create_video_thumbnail(vid_h)
    assert thumb_h2 == thumb_h

    # 2. Video dọc 9:16 -> không kéo méo, xuất 480x270 có nền mờ hai bên
    vid_v = _make_test_video(tmp_path / "short_9x16.mp4", size="360x640", duration=4.5)
    thumb_v, meta_v = svc.get_or_create_video_thumbnail(vid_v)
    assert thumb_v is not None and thumb_v.is_file()
    assert meta_v.is_vertical is True

    # 3. Hover preview frames
    frames = svc.get_or_create_hover_preview_frames(vid_h, count=4)
    assert len(frames) == 4

    # 4. Chọn lại thumbnail tại mốc giây cụ thể
    custom = svc.extract_thumbnail_at_sec(vid_h, 2.5)
    assert custom is not None and custom.is_file()


def test_project_classification_prefs_and_db_helpers(tmp_path: Path) -> None:
    srt_only = tmp_path / "S01E005.srt"
    srt_only.write_text("1\n00:00:00,000 --> 00:00:02,000\nXin chào\n", encoding="utf-8")
    p_srt = Project(id=1, name="S01E005", source_path=str(srt_only), source_format="srt")
    mt, _s, lv = classify_project_media(p_srt)
    assert mt == "srt" and lv is None

    # SRT có video cùng tên trong cùng thư mục -> srt_with_video
    vid_pair = tmp_path / "S01E008.mp4"
    vid_pair.write_bytes(b"fake")
    srt_pair = tmp_path / "S01E008.srt"
    srt_pair.write_text("1\n00:00:00,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    p_pair = Project(id=2, name="S01E008", source_path=str(srt_pair), source_format="srt")
    mt2, _s2, lv2 = classify_project_media(p_pair)
    assert mt2 == "srt_with_video" and lv2 == vid_pair

    prefs = HomeProjectPrefsStore(tmp_path / "prefs.json")
    assert prefs.toggle_flag("1", "favorite") is True
    assert prefs.toggle_flag("1", "pinned") is True
    prefs.update("1", hidden=True)
    prefs2 = HomeProjectPrefsStore(tmp_path / "prefs.json")
    assert prefs2.get("1")["favorite"] is True
    assert prefs2.get("1")["hidden"] is True

    db = Database(tmp_path / "test.db")
    created = db.create_project(Project(name="OldName", source_path=str(srt_only), source_format="srt"))
    assert created.id is not None
    db.rename_project(created.id, "NewName")
    db.update_project_source_path(created.id, str(srt_pair))
    loaded = db.list_projects()[0]
    assert loaded.name == "NewName"
    assert loaded.source_path == str(srt_pair)
    assert db.count_segments(created.id) == 0


def test_real_system_metrics_and_home_view_offscreen(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication

    from ui.views.home_view import HomeView

    assert HOME_DESIGN_TOKENS["main_bg"] == "#09090D"
    assert HOME_DESIGN_TOKENS["brand_red"] == "#FF003C"

    snap = collect_system_metrics(Path("d:/Demo98_Vietsub"))
    assert snap.cpu_threads >= 1
    assert snap.disk_total_gb > 0
    assert set(snap.ai_statuses.keys()) == {"FFmpeg", "Whisper", "Translation API", "TTS Engine", "GPU Acceleration"}

    app = QApplication.instance() or QApplication([])
    hv = HomeView(
        on_new_project=lambda: None,
        on_add_video=lambda: None,
        on_open_downloader=lambda: None,
        on_open_project=lambda _pid: None,
        on_open_ai_manager=lambda: None,
        on_open_settings=lambda: None,
        prefs_path=tmp_path / "home_prefs.json",
        thumb_cache_dir=tmp_path / "thumb_cache",
    )
    assert len(hv._qa_cards) == 6
    assert len(hv._sys_cards) == 4
    assert not hv.hero_banner.lbl_logo.pixmap().isNull()

    hv.set_active_processing(active=True, video_name="S01E008.mp4", stage_text="Đang lồng tiếng", percent=68, eta_text="02:35")
    assert hv.active_proc_bar.isHidden() is False
    hv.set_active_processing(active=False)
    assert hv.active_proc_bar.isHidden() is True

    hv.set_projects([Project(id=10, name="S01E010", source_format="srt", updated_at="2026-12-24T12:00:00+00:00")])
    assert hv.lbl_proj_count.text() == "1"
    hv._toggle_view_mode()
    assert hv._list_mode is True
    app.processEvents()
    hv.close()
