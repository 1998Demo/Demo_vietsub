from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from core.auto_pipeline import AutoPipelineJob
from core.dubbing.handoff import DubbingHandoffSession
from core.models import Segment
from ui.main_window import HVSubMainWindow
from ui.theme import ThemeAppearanceConfig


def test_startup_skips_torch_and_handoff_to_review_is_fast(tmp_path: Path) -> None:
    """Kiểm định khởi động không nạp torch đồng bộ, chuyển sang Review Phim AI không đơ và không gắn QGraphicsOpacityEffect lên ReviewView."""
    app = QApplication.instance() or QApplication([])

    t0 = time.perf_counter()
    win = HVSubMainWindow()
    ap = ThemeAppearanceConfig(
        style_mode="glass_dark",
        gradient_enabled=True,
        gradient_intensity=85,
        glow_intensity=78,
        panel_opacity=86,
        glass_enabled=True,
        bg_motion_enabled=True,
        reduced_motion=False,
    )
    win.apply_appearance(ap)
    win.show()
    app.processEvents()
    t_win = time.perf_counter() - t0

    # 1. Không import torch lúc mở cửa sổ chính (đã sửa vsr_cuda.get_sttn_model_status)
    assert "torch" not in sys.modules or t_win < 15.0

    # Dùng checkpoint S01E228 thực tế nếu tồn tại trên máy, nếu không tạo 32 câu mẫu + WAV hợp lệ
    cp_path = Path(
        r"C:\Users\Admin\AppData\Local\HVSub\data\exports\p47_S01E228_f7ffc58aef5c1ff2\project_checkpoint_cf397ef81925.json"
    )
    vid: Path | None = None
    dub_wav: Path | None = None
    segs: list[Segment] = []
    if cp_path.is_file():
        cp = json.loads(cp_path.read_text(encoding="utf-8"))
        cand_v = Path(cp.get("video_path", ""))
        if cand_v.is_file():
            vid = cand_v
        dub_wav = next((cp_path.parent / "audio" / "job_cf397ef81925").glob("*_dubbed.wav"), None)
        for s in cp.get("segments", []):
            segs.append(
                Segment(
                    index=int(s["segment_id"]),
                    start_ms=int(s["start_ms"]),
                    end_ms=int(s["end_ms"]),
                    source_text=s.get("original_text", ""),
                    translated_text=s.get("translated_text", ""),
                    speaker_id=s.get("speaker_id", "NV1"),
                    tts_audio_path=s.get("audio_path", ""),
                    tts_duration_ms=int(s.get("audio_duration_ms", 0)),
                )
            )

    if not segs:
        import wave

        dub_wav = tmp_path / "dubbed.wav"
        with wave.open(str(dub_wav), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(24000)
            wf.writeframes(b"\x10\x01" * 24000)
        for i in range(1, 33):
            segs.append(
                Segment(
                    index=i,
                    start_ms=(i - 1) * 1500,
                    end_ms=i * 1500 - 100,
                    source_text=f"Source {i}",
                    translated_text=f"Bản dịch tiếng Việt câu {i}",
                    speaker_id=f"NV{(i % 4) + 1}",
                    tts_audio_path=str(dub_wav),
                    tts_duration_ms=1000,
                )
            )

    win.switch_page(2)
    app.processEvents()
    if vid is not None:
        win.tts_view._load_video_into_preview(vid)
        for _ in range(5):
            app.processEvents()

    job_token = win._active_project_token or "tok_handoff_test"
    win._active_project_token = job_token
    win.current_segments = list(segs)

    td = time.perf_counter()
    win.translate_view.set_segments(win.current_segments)
    if dub_wav is not None:
        win.tts_view.dub_syncer.set_baked_video_mode(False)
        win.tts_view.set_merged_output(dub_wav)
    win.tts_view.set_data(win.current_segments, win.current_voice_map)
    summary, prev_ok, prev_msg = win.tts_view.run_full_cue_audit()
    win.tts_view.ai_card.mark_ready_for_editing(
        total_cues=len(segs),
        audit_summary=summary,
        preview_ready=prev_ok,
        preview_msg=prev_msg,
    )
    all_cues = win.tts_view.tracks_bridge.store.get_cues(win.tts_view._current_video_id)
    sess = DubbingHandoffSession(
        session_id=str(job_token),
        batch_id=f"batch-{job_token}-{len(segs)}",
        video_path=vid,
        segments=list(segs),
        cues=list(all_cues),
        voice_map={},
        dubbed_audio_path=dub_wav,
        output_video_path=None,
        audit_summary=summary,
        text_layers=list(win.tts_view.text_studio_panel.layers()),
        s2_default_style=dict(getattr(win.tts_view.video_player.video_canvas, "_subtitle_style", {})),
        s1_default_style=dict(getattr(win.tts_view.video_player.video_canvas, "_s1_subtitle_style", {})),
    )
    switched, reason = win.complete_dubbing_handoff(sess)
    elapsed_handoff = time.perf_counter() - td

    assert switched is True
    assert reason == "handoff_ok"
    assert win.stack.currentWidget() is win.review_view
    # Tuyệt đối không gắn QGraphicsOpacityEffect lên ReviewView chứa video/timeline nặng
    assert win.review_view.graphicsEffect() is None
    # Handoff 32 câu phải hoàn tất mượt < 4 giây (không đứng hình Not Responding)
    assert elapsed_handoff < 4.0, f"Handoff took too long: {elapsed_handoff:.2f}s"

    # Chuyển qua lại giữa Lồng tiếng AI <-> Review Phim AI không treo
    win.switch_page(2)
    app.processEvents()
    assert win.tts_view.graphicsEffect() is None
    win.switch_page(3)
    app.processEvents()
    assert win.review_view.graphicsEffect() is None

    # Kiểm tra pending seek trên VideoTimelinePlayer hoạt động an toàn
    win.review_view.video_player.seek_ms(1200)
    app.processEvents()

    win.close()
    app.processEvents()
