from __future__ import annotations

import os
import subprocess
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.models import Segment
from core.video_cut_service import (
    cut_video_segments_ffmpeg,
    detect_duplicate_and_missing_episodes,
    generate_episode_seo,
    invert_cut_ranges,
    natural_episode_sort_key,
    parse_timestamp_ranges,
    plan_cut_by_duration,
    plan_cut_by_parts,
    plan_short_episodes,
    render_short_episodes_ffmpeg,
)
from core.video_merger import merge_videos_ffmpeg, probe_video_clip
from ui.views.video_cut_views import ShortClipSEOView, VideoCutView
from ui.widgets.sidebar_nav import SIDEBAR_MENU_REGISTRY


def _gen_mp4(ffmpeg: str, out: Path, *, w: int = 320, h: int = 180, fps: int = 24, dur: int = 4, audio: bool = True) -> Path:
    cmd = [ffmpeg, "-y", "-f", "lavfi", "-i", f"testsrc2=size={w}x{h}:rate={fps}:duration={dur}"]
    if audio:
        cmd.extend(["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}"])
    cmd.extend(["-c:v", "libx264", "-pix_fmt", "yuv420p"])
    if audio:
        cmd.extend(["-c:a", "aac", "-shortest"])
    else:
        cmd.append("-an")
    cmd.append(str(out))
    res = subprocess.run(cmd, capture_output=True, check=False)
    assert res.returncode == 0 and out.is_file(), res.stderr.decode(errors="ignore")
    return out


def test_01_video_cut_all_5_modes_real_ffmpeg(tmp_path: Path) -> None:
    ae = AudioEngine()
    ff = str(ae._resolve_ffmpeg())
    src = _gen_mp4(ff, tmp_path / "source_6s.mp4", dur=6, audio=True)

    # Mode 2: Duration (2.5s -> 3 segments, final segment preserved!)
    d_ranges = plan_cut_by_duration(6.0, 2.5)
    assert len(d_ranges) == 3 and d_ranges[-1].end_sec == 6.0

    # Mode 3: Parts (3 equal parts)
    p_ranges = plan_cut_by_parts(6.0, 3)
    assert len(p_ranges) == 3 and p_ranges[0].duration_sec == 2.0
    outs = cut_video_segments_ffmpeg(src, p_ranges, tmp_path / "cut_parts", ffmpeg_path=ff, fast_copy=False)
    assert len(outs) == 3
    for fp in outs:
        info = probe_video_clip(fp, ffmpeg_path=ff)
        assert info.probe_ok and info.has_audio and 1.6 <= info.duration_sec <= 2.4

    # Mode 4 + Mode 5: Parse timestamp range to remove middle [2s..4s] -> keep & join [0..2s] + [4..6s] = ~4s
    rm = parse_timestamp_ranges("00:00:02 - 00:00:04", 6.0)
    kept = invert_cut_ranges(rm, 6.0)
    assert len(kept) == 2
    joined = cut_video_segments_ffmpeg(src, kept, tmp_path / "cut_remove", ffmpeg_path=ff, join_kept_segments=True)
    assert len(joined) == 1
    j_info = probe_video_clip(joined[0], ffmpeg_path=ff)
    assert j_info.probe_ok and j_info.has_audio and 3.5 <= j_info.duration_sec <= 4.5


def test_02_short_clip_seo_9_16_blur_bg_and_csv_export(tmp_path: Path) -> None:
    ae = AudioEngine()
    ff = str(ae._resolve_ffmpeg())
    src = _gen_mp4(ff, tmp_path / "film_landscape.mp4", w=320, h=180, dur=6, audio=True)

    segs = [
        Segment(index=1, start_ms=0, end_ms=2800, source_text="A", translated_text="Mở đầu đại chiến cổ trang."),
        Segment(index=2, start_ms=2900, end_ms=5900, source_text="B", translated_text="Cao trào bất ngờ cuối tập."),
    ]
    eps = plan_short_episodes(6.0, target_sec=3.0, min_sec=2.0, max_sec=4.0, segments=segs, series_name="CoTrang")
    assert len(eps) == 2
    assert abs(eps[0].end_sec - 2.8) < 0.05  # Cắt đúng điểm kết thúc câu thoại, không cắt ngang!
    for ep in eps:
        generate_episode_seo(ep, series_name="CoTrang", style="Phim cổ trang")
        assert "CoTrang" in ep.seo.main_title and len(ep.seo.hashtags) >= 3

    rendered = render_short_episodes_ffmpeg(
        src, eps, tmp_path / "shorts_out", preset_id="tiktok", fit_mode="blur_bg", series_name="CoTrang", ffmpeg_path=ff
    )
    assert len(rendered) == 2
    for ep in rendered:
        v_info = probe_video_clip(Path(ep.output_video), ffmpeg_path=ff)
        assert v_info.probe_ok and v_info.width == 1080 and v_info.height == 1920 and v_info.has_audio
        assert Path(ep.output_thumb).is_file()
    assert (tmp_path / "shorts_out" / "CoTrang_SEO_List.csv").is_file()


def test_03_long_video_merge_natural_sort_missing_detect_and_mixed_specs(tmp_path: Path) -> None:
    ae = AudioEngine()
    ff = str(ae._resolve_ffmpeg())

    # Natural sort & missing/duplicate episode detector
    names = [Path("Tap 10.mp4"), Path("Tap 2.mp4"), Path("Tap 1.mp4"), Path("Tap 4.mp4"), Path("Tap 2.mp4")]
    ordered = sorted(names, key=natural_episode_sort_key)
    assert [p.name for p in ordered] == ["Tap 1.mp4", "Tap 2.mp4", "Tap 2.mp4", "Tap 4.mp4", "Tap 10.mp4"]
    diag = detect_duplicate_and_missing_episodes(ordered)
    assert "Tap 2.mp4" in diag["duplicates"]
    assert 3 in diag["missing_episodes"]

    # Merge mixed FPS (24 vs 30), mixed resolution (320x180 vs 480x270), mixed audio (with vs without audio)
    c1_p = _gen_mp4(ff, tmp_path / "Tap 1.mp4", w=320, h=180, fps=24, dur=2, audio=True)
    c2_p = _gen_mp4(ff, tmp_path / "Tap 2.mp4", w=480, h=270, fps=30, dur=2, audio=False)
    clips = [probe_video_clip(c1_p, ffmpeg_path=ff), probe_video_clip(c2_p, ffmpeg_path=ff)]
    out_mp4 = tmp_path / "merged_long.mp4"
    res = merge_videos_ffmpeg(clips=clips, output_path=out_mp4, ffmpeg_path=ff, mode="auto")
    assert res.output_path.is_file()
    out_info = probe_video_clip(out_mp4, ffmpeg_path=ff)
    assert out_info.probe_ok and out_info.has_audio and 3.5 <= out_info.duration_sec <= 4.5


def test_04_sidebar_4_cut_merge_menus_and_views_render() -> None:
    app = QApplication.instance() or QApplication([])
    cut_group = next(m for m in SIDEBAR_MENU_REGISTRY if m.id == "cut_merge")
    assert [c.id for c in cut_group.children] == ["cut_editor", "cut_video", "cut_short_seo", "cut_merge_batch"]
    assert [c.label for c in cut_group.children] == ["Edit/Ghép video", "Cắt video", "Cắt tập ngắn & SEO", "Ghép video dài"]

    ae = AudioEngine()
    v_cut = VideoCutView(ae)
    v_seo = ShortClipSEOView(ae)
    assert v_cut.btn_start_cut.text().strip() == "Bắt đầu cắt"
    assert v_seo.btn_create_all.text().replace("&&", "&").strip() == "Tạo tập & SEO"
    v_cut.close()
    v_seo.close()
