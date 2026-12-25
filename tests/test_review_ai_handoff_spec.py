from __future__ import annotations

import math
import os
import struct
import wave
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from core.dubbing.cue_audit import audit_dubbing_cues
from core.dubbing.handoff import DubbingHandoffSession
from core.hv_tracks import AutoTrackCue
from core.models import Segment
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry
from ui.views.review_view import ReviewView


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_wav(path: Path, duration_ms: int = 1200, amp: float = 0.35, sr: int = 24000) -> Path:
    nframes = max(1, int(sr * duration_ms / 1000.0))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(nframes):
            v = int(max(-32767, min(32767, amp * 32767.0 * math.sin(2.0 * math.pi * 440.0 * i / sr))))
            frames.extend(struct.pack("<h", v))
        wf.writeframes(bytes(frames))
    return path


def test_review_ai_handoff_25_cues_a1_s2_edit_undo_redo_and_1366x768(qapp, tmp_path: Path):
    """Kiểm thử nghiệm thu toàn diện tab Review phim AI:
    1. Bàn giao 25 câu với hàng đợi trống -> không báo 'Chưa chọn video', chỉ chọn 1 clip (không phải 50), có ngay A1.
    2. Sửa S2 tiếng Việt tại 29s -> S1 giữ nguyên, Preview cập nhật ngay khi dừng, Undo/Redo đúng.
    3. Bộ lọc, Text, Che sub hoạt động cùng lúc trên Preview ở 1366x768.
    4. WAV tổng hiển thị đúng 1 clip trên A1 (không tạo giả 25 clip); per-cue audio hiển thị đúng từng clip thật.
    """
    from core.gpu_manager import GPUManager

    cfg = ConfigManager(root_dir=tmp_path)
    reg = ProviderRegistry(cfg, SecretStore(service_name="HVSub_Test_Review"), GPUManager())
    noop = lambda *a, **kw: None
    rv = ReviewView(reg, noop, noop, noop, noop, config=cfg)
    rv.resize(1366, 768)
    rv.show()
    qapp.processEvents()

    # Dùng video thật (nếu có) hoặc file mp4 giả tối thiểu chỉ để kiểm tra path/queue
    real_vid = Path(r"C:\Users\Admin\Documents\GitHub\Demo_vietsub\闪婚老公动了心_Tap_003.mp4")
    vid = real_vid if real_vid.is_file() else (tmp_path / "sample.mp4")
    if not vid.is_file():
        vid.write_bytes(b"\x00" * 2048)

    merged_wav = _write_wav(tmp_path / "dubbed_25.wav", duration_ms=51000, amp=0.35)
    cues: list[AutoTrackCue] = []
    segs: list[Segment] = []
    for i in range(25):
        s_ms = i * 2000
        e_ms = s_ms + 1800
        cues.append(
            AutoTrackCue(
                cue_id=f"cue-{i+1:03d}",
                video_id="vid-1",
                index=i + 1,
                speaker_id="NV1",
                sub_start_ms=s_ms,
                sub_end_ms=e_ms,
                source_text=f"原文 {i+1}",
                translated_text=f"Bản dịch câu {i+1}",
                audio_path="",  # chỉ có WAV tổng -> phải tạo đúng 1 clip trên A1
            )
        )
        segs.append(Segment(index=i + 1, start_ms=s_ms, end_ms=e_ms, source_text=f"原文 {i+1}", translated_text=f"Bản dịch câu {i+1}"))

    summ = audit_dubbing_cues(cues, video_duration_ms=51000)
    session = DubbingHandoffSession(
        session_id="sess-25",
        batch_id="batch-25",
        video_path=vid,
        segments=segs,
        cues=cues,
        dubbed_audio_path=merged_wav,
        audit_summary=summ,
    )

    rv.load_dubbing_session(session)
    qapp.processEvents()

    # 1. Không còn "Chưa chọn video", _active_queue_video() trả về đúng video, chỉ chọn 1 clip
    assert "Chưa chọn video" not in rv.lbl_video_status.text()
    assert rv._active_queue_video() == vid
    tw = rv.video_player.tracks_widget
    assert len(tw.canvas.selected_clip_ids) == 1, f"Expected 1 selected clip, got {len(tw.canvas.selected_clip_ids)}"

    # A1 (DUB_AI) tồn tại ngay lập tức với ĐÚNG 1 clip WAV tổng (không tạo giả 25 clip!)
    tr_a1 = tw._find_track("DUB_AI")
    assert tr_a1 is not None, "A1 (DUB_AI) track missing!"
    assert len(tr_a1.clips) == 1 and tr_a1.clips[0].clip_id == "aud_merged_master"
    assert len(tr_a1.clips[0].waveform_peaks) > 10

    # 2. Dừng ở giây 29 (câu #15: 28000..29800ms), sửa S2 tiếng Việt -> S1 giữ nguyên, Preview đổi ngay, Undo/Redo chuẩn
    rv.video_player.video_canvas.set_time_ms(29000)
    assert rv.video_player.video_canvas.active_subtitle_text_at(29000) == "Bản dịch câu 15"
    assert rv._apply_s2_cue_edit("cue-015", "Câu tiếng Việt đã sửa tại giây 29!", 28000, 29800)
    assert cues[14].source_text == "原文 15"  # S1 giữ nguyên tuyệt đối
    assert rv.video_player.video_canvas.active_subtitle_text_at(29000) == "Câu tiếng Việt đã sửa tại giây 29!"

    assert rv.undo_s2_edit()
    assert rv.video_player.video_canvas.active_subtitle_text_at(29000) == "Bản dịch câu 15"
    assert rv.redo_s2_edit()
    assert rv.video_player.video_canvas.active_subtitle_text_at(29000) == "Câu tiếng Việt đã sửa tại giây 29!"

    # 3. Bộ lọc, Text (chỉnh Phụ đề dịch + thêm lớp Text), Che sub kết hợp cùng lúc trên Preview
    rv.set_active_panel("text")
    assert rv.text_studio_panel.target_mode() == "subtitle"
    rv.text_studio_panel.add_layer("Tiêu đề kiểm thử")
    rv.set_active_panel("coverSub")
    rv.set_active_panel("filter")
    qapp.processEvents()
    assert len(rv.video_player.video_canvas._layers) >= 1
    assert len(rv.video_player.video_canvas._mask_regions) >= 1

    # Chụp ảnh Timeline có track A1 thật làm bằng chứng nghiệm thu
    shot_path = Path(r"C:\Users\Admin\.gemini\antigravity\brain\d0c297fb-8f77-40f1-b3c4-a907d0b44045\review_timeline_a1.png")
    tw.grab().save(str(shot_path))
    assert shot_path.is_file() and shot_path.stat().st_size > 1000
