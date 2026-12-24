from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from core.models import Segment
from core.timeline_sync import (
    apply_translation_reply,
    apply_voice_offset_to_clips,
    audio_position,
    audit_timeline_sync,
    bounds,
    geometry,
    retime_segment,
    shift_segments,
    stamp_ms,
    target_ms,
    voice_range,
)
from ui.widgets.tracks_timeline import TimelineClip, TracksTimelineWidget


def test_sync_core_96s_video_114s_sub_99s_dub_primitives() -> None:
    """Tái hiện đúng kịch bản ANTI-Timeline.txt: video 96s, phụ đề 114s, giọng 99s."""
    d_96s = 96_000

    assert stamp_ms(62_300) == "00:01:02,300"
    assert bounds(94_000, 96_000, d_96s) == ""
    assert bounds(94_000, 114_000, d_96s) == "Vượt cuối video"
    assert bounds(96_000, 102_000, d_96s) == "Ngoài video"

    # Voice range & audio_position (Preview + Render)
    assert voice_range(0, 99_000, d_96s).after == 3_000
    assert voice_range(-3_000, 99_000, d_96s).before == 3_000
    assert audio_position(200, 500, 900) is None
    assert audio_position(23_000, 500, 99_000) == 22_500
    assert audio_position(99_000, 0, 99_000) is None

    # Retime giữ nguyên bản gốc & chặn vượt biên
    orig = Segment(index=5, start_ms=94_000, end_ms=114_000, source_text="Hello")
    fixed = retime_segment(orig, "00:01:34,000", "00:01:36,000", d_96s)
    assert fixed.end_ms == 96_000
    assert orig.end_ms == 114_000  # Không làm mất bản gốc
    with pytest.raises(ValueError):
        retime_segment(orig, "00:01:34,000", "00:01:38,000", d_96s)

    # Shift từ chối nếu làm mất câu ở đầu hoặc cuối video
    with pytest.raises(ValueError, match="mất câu"):
        shift_segments([Segment(index=1, start_ms=0, end_ms=114_000, source_text="A")], -18_000, d_96s)

    # Apply chặn callback của job cũ và giữ câu sửa tay
    s1 = Segment(index=5, start_ms=1_000, end_ms=3_000, source_text="Hi", translated_text="")
    s2 = Segment(index=6, start_ms=4_000, end_ms=6_000, source_text="Bye", translated_text="Giữ tay")
    with pytest.raises(ValueError, match="Sai tác vụ"):
        apply_translation_reply([s1, s2], "JOB_NEW", "JOB_OLD", [{"id": 5, "vi": "Chào"}])
    applied = apply_translation_reply([s1, s2], "JOB_NEW", "JOB_NEW", [{"id": 5, "vi": "Chào"}])
    assert applied[0].translated_text == "Chào"
    assert applied[1].translated_text == "Giữ tay"


def test_sync_zoom_accuracy_under_1px_at_25_48_100_200_and_23s() -> None:
    """Sai số hiển thị <= 1 pixel ở zoom 25%, 48%, 100%, 200%, nhảy tới giây 23."""
    base_pps = 40.0
    for z in (0.25, 0.48, 1.0, 2.0):
        pps = base_pps * z
        left, width = geometry(94_000, 114_000, pps)
        assert abs(left - 94.0 * pps) < 1e-6
        assert abs(width - 20.0 * pps) < 1e-6
        # Nhảy tới giây 23 -> nội suy ngược đúng 23000ms (sai số 0ms)
        assert target_ms(23.0 * pps, pps, 96_000) == 23_000
        # Seek vượt biên 114s trên video 96s -> clamp về 96000ms
        assert target_ms(114.0 * pps, pps, 96_000) == 96_000


def test_audit_timeline_sync_detects_overflow_and_allows_cross_speaker_overlap() -> None:
    segs = [
        Segment(index=1, start_ms=10_000, end_ms=14_000, source_text="A", speaker_id="NV1"),
        Segment(index=2, start_ms=12_000, end_ms=16_000, source_text="B", speaker_id="NV2"),  # Khác nhân vật -> cho phép!
        Segment(index=3, start_ms=94_000, end_ms=114_000, source_text="C", speaker_id="NV1"),  # Vượt cuối 96s (+18s)
    ]
    audit = audit_timeline_sync(
        segs,
        video_duration_ms=96_000,
        dubbed_audio_duration_ms=99_000,
        voice_offset_ms=0,
    )
    codes = [w.code for w in audit.warnings]
    assert "OVERFLOW_VIDEO_END" in codes
    assert "TTS_OVERFLOW_VIDEO" in codes
    assert "SAME_SPEAKER_OVERLAP" not in codes  # NV1 & NV2 khác nhân vật -> không cảnh báo oan!
    assert audit.display_extent_ms == 114_000  # Không che giấu clip vượt biên!

    # Voice offset áp dụng cho bộ Render theo mốc tuyệt đối
    shifted_clips = apply_voice_offset_to_clips([(1000, Path("a.wav"), 1), (5000, Path("b.wav"), 2)], 500)
    assert shifted_clips[0][0] == 1500 and shifted_clips[1][0] == 5500


def test_desktop_tracks_timeline_reports_real_sync_warnings_for_96s_scenario() -> None:
    app = QApplication.instance() or QApplication([])
    w = TracksTimelineWidget()
    w.load_video_clip("film_96s.mp4", 96_000)

    t1 = w._find_track("T1")
    assert t1 is not None
    t1.clips = [TimelineClip(clip_id="s_114", label="Câu vượt 114s", start_ms=94_000, end_ms=114_000)]

    a1 = w.add_track("A")
    a1.clips = [TimelineClip(clip_id="dub_99", label="Giọng 99s", start_ms=0, end_ms=99_000)]

    msgs = w.recompute_sync_warnings()
    assert len(msgs) == 2
    assert "2 cảnh báo" in w.btn_sync_warnings.text()
    assert w.canvas.video_duration_ms == 96_000
    assert w.canvas.duration_ms >= 114_000  # Không cắt/giấu clip lỗi sau 96s!
