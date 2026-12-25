from __future__ import annotations

import math
import os
import struct
import time
import wave
from dataclasses import dataclass
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.dub_preview_sync import TimelineDubAudioSyncer
from core.dubbing.cue_audit import audit_dubbing_cues, inspect_wav_health, sanitize_log_text
from ui.views.tts_view import TTSView
from ui.widgets.ai_processing_card import AIProcessingCard


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _write_wav(path: Path, duration_ms: int = 800, amp: float = 0.35, freq: float = 440.0, sr: int = 24000) -> Path:
    nframes = max(1, int(sr * duration_ms / 1000.0))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(nframes):
            v = int(max(-32767, min(32767, amp * 32767.0 * math.sin(2.0 * math.pi * freq * i / sr))))
            frames.extend(struct.pack("<h", v))
        wf.writeframes(bytes(frames))
    return path


@dataclass
class _MockCue:
    cue_id: str
    index: int
    start_ms: int
    end_ms: int
    source_text: str
    translated_text: str
    speaker_id: str = "NV1"
    voice_id: str = "vi-VN-HoaiMyNeural"
    audio_path: str = ""
    audio_duration_ms: int = 0
    error: str = ""
    manual_edited: bool = False

    @property
    def sub_start_ms(self) -> int:
        return self.start_ms

    @property
    def sub_end_ms(self) -> int:
        return self.end_ms

    @property
    def effective_audio_start_ms(self) -> int:
        return self.start_ms


def test_case1_merged_audio_handoff_and_mtime_reload(qapp, tmp_path: Path):
    """Ca 1: Video không SRT đi thẳng tới Preview có tiếng, nạp lại đúng khi WAV bị ghi đè, không cần Render."""
    wav_path = _write_wav(tmp_path / "dubbed.wav", duration_ms=1200, amp=0.4)
    syncer = TimelineDubAudioSyncer()
    ok0, _ = syncer.is_preview_audio_ready()
    assert not ok0

    syncer.set_merged_dub_audio(wav_path)
    ok1, msg1 = syncer.is_preview_audio_ready()
    assert ok1, msg1
    assert not syncer.dub_audio_out.isMuted()
    first_mtime = syncer._merged_dub_mtime

    # Ghi đè file cùng đường dẫn với mtime mới -> bắt buộc phát hiện & nạp lại
    time.sleep(0.05)
    _write_wav(wav_path, duration_ms=1500, amp=0.5)
    os.utime(wav_path, (first_mtime + 2.0, first_mtime + 2.0))
    syncer.set_merged_dub_audio(wav_path)
    assert syncer._merged_dub_mtime > first_mtime

    # Giả lập lỗi player -> reset_player khôi phục không cần gọi lại AI
    syncer._on_dub_error(None, "Audio device lost")
    ok_err, msg_err = syncer.is_preview_audio_ready()
    assert not ok_err and "Audio device lost" in msg_err
    syncer.reset_player()
    ok_rec, _ = syncer.is_preview_audio_ready()
    assert ok_rec


def test_case2_49_cues_with_3_forced_tts_errors_and_single_retry(qapp, tmp_path: Path):
    """Ca 2: 49 câu với 3 câu lỗi TTS (#7, #21, #45) -> 46 đạt, 3 lỗi; sửa riêng câu #21 -> còn 2 lỗi, 46 câu cũ nguyên vẹn."""
    good_wav = _write_wav(tmp_path / "good.wav", duration_ms=900, amp=0.35)
    cues: list[_MockCue] = []
    failed_1based = {7, 21, 45}
    for i in range(49):
        n = i + 1
        cues.append(
            _MockCue(
                cue_id=f"cue-{n:03d}",
                index=n,
                start_ms=i * 1500,
                end_ms=i * 1500 + 1200,
                source_text=f"Source {n}",
                translated_text=f"Bản dịch {n}",
                audio_path="" if n in failed_1based else str(good_wav),
                audio_duration_ms=0 if n in failed_1based else 900,
                error="TTS timeout" if n in failed_1based else "",
            )
        )

    summary = audit_dubbing_cues(cues, video_duration_ms=80000)
    assert summary.total == 49
    assert summary.ok_count == 46
    assert summary.error_count == 3
    assert summary.first_error_cue_index == 6  # câu #7 (0-based = 6)

    card = AIProcessingCard()
    card.show()
    card.mark_ready_for_editing(total_cues=49, audit_summary=summary, preview_ready=True, preview_msg="OK")
    assert "3 lỗi" in card.lbl_mode_badge.text()
    assert "Chạy lại 3 lỗi" in card.btn_primary.text()
    assert not card.btn_retry_all_errors.isHidden()

    # Chạy lại riêng câu #21 -> giữ nguyên ID 46 câu cũ, còn đúng 2 lỗi
    cues[20].audio_path = str(good_wav)
    cues[20].audio_duration_ms = 900
    cues[20].error = ""
    summary2 = audit_dubbing_cues(cues, video_duration_ms=80000)
    assert summary2.ok_count == 47
    assert summary2.error_count == 2
    assert [c.cue_id for c in cues if c.cue_id != "cue-021"][:5] == ["cue-001", "cue-002", "cue-003", "cue-004", "cue-005"]


def test_case3_and_4_edge_cases_silence_overlap_redaction_and_blocked_tts(tmp_path: Path):
    """Ca 3 & 4: File rỗng, im lặng, vượt khung, chồng tiếng cùng vai vs khác vai, dịch lỗi không đếm trùng 2 lỗi, lọc khóa bí mật."""
    empty_wav = tmp_path / "empty.wav"
    empty_wav.write_bytes(b"RIFF" + b"\x00" * 10)
    silent_wav = _write_wav(tmp_path / "silent.wav", duration_ms=700, amp=0.0001)
    long_wav = _write_wav(tmp_path / "long.wav", duration_ms=2500, amp=0.35)
    ok_wav = _write_wav(tmp_path / "ok.wav", duration_ms=800, amp=0.35)

    r_empty, _, _, _ = inspect_wav_health(empty_wav)
    assert not r_empty
    r_sil, dur_sil, rms_sil, _ = inspect_wav_health(silent_wav)
    assert r_sil and dur_sil >= 650 and rms_sil < 0.0025

    cues = [
        _MockCue("c1", 1, 0, 1000, "Hi", "", audio_path=""),  # Dịch lỗi -> TTS chờ dịch (chỉ 1 lỗi gốc)
        _MockCue("c2", 2, 1000, 2000, "A", "B", audio_path=str(empty_wav), error="Bearer sk-secret12345678901234567"),
        _MockCue("c3", 3, 2000, 3000, "C", "D", audio_path=str(silent_wav)),
        _MockCue("c4", 4, 3000, 4000, "E", "F", speaker_id="NV1", audio_path=str(long_wav)),
        _MockCue("c5", 5, 3500, 4500, "G", "H", speaker_id="NV2", audio_path=str(ok_wav)),  # Khác vai chồng -> KHÔNG phải lỗi mặc định
    ]
    summary = audit_dubbing_cues(cues, video_duration_ms=5000)
    codes = {i.code for i in summary.issues}
    assert "EMPTY_TRANSLATION" in codes
    assert "UNREADABLE_AUDIO" in codes
    assert "SILENT_AUDIO" in codes
    assert "AUDIO_OVERFLOW" in codes
    assert "TIMING_OVERLAP" not in codes  # NV1 và NV2 nói cùng lúc không bị báo lỗi giả
    assert summary.blocked_count == 1
    assert summary.error_count == 2  # chỉ c1 (dịch) + c2 (audio hỏng), không đếm c1 thành 2 lỗi!
    assert "sk-secret" not in sanitize_log_text("Error Bearer sk-secret12345678901234567 AIzaSyD12345678901234567890123")


def test_case5_tts_view_layout_unlock_focus_and_all_8_panels(qapp):
    """Ca 5: Mở khóa bố cục, Phóng lớn Preview, Khôi phục mặc định và mở đủ 8 bảng công cụ >= 300px."""
    noop = lambda *a, **kw: None
    v = TTSView(noop, noop, noop, noop)
    v.resize(1600, 900)
    v.show()
    qapp.processEvents()

    for pid in ("filter", "subtitle", "text", "watermark", "overlay", "coverSub", "thumbnail", "voiceRole"):
        v.toggle_tool_panel(pid)
        qapp.processEvents()
        assert v.right_panel.isVisible() and v.right_panel.width() >= 300, f"{pid} failed to expand"

    # Phóng lớn Preview ẩn bảng hai bên, tắt thì khôi phục
    v.btn_focus_preview.setChecked(True)
    qapp.processEvents()
    assert not v.source_video_panel.isVisible()
    assert not v.right_column_wrap.isVisible()

    v.reset_default_layout()
    qapp.processEvents()
    assert v.source_video_panel.isVisible()
    assert v.right_column_wrap.isVisible()
    assert not v.right_panel.isVisible()


def test_priority1_handoff_49_ok_and_46_ok_3_err_and_guards(qapp, tmp_path: Path):
    """Ưu tiên số 1: Chuyển 1 lần sang 'review_ai' cho 49/49 và 46/49, chặn trùng/hủy/sai video/chạy lại cục bộ."""
    from core.dubbing.handoff import DubbingHandoffSession, HandoffCoordinator

    wav = _write_wav(tmp_path / "merged_dub.wav", duration_ms=1000, amp=0.4)
    good_cues = [
        _MockCue(f"c{i+1}", i + 1, i * 1000, i * 1000 + 800, f"Src {i+1}", f"Dịch {i+1}", audio_path=str(wav), audio_duration_ms=800)
        for i in range(49)
    ]
    summ_ok = audit_dubbing_cues(good_cues, video_duration_ms=60000)
    assert summ_ok.ok_count == 49 and summ_ok.error_count == 0

    coord = HandoffCoordinator()
    coord.set_active_session("sess-A")

    # 1) 49/49 đạt -> chuyển 1 lần duy nhất
    s1 = DubbingHandoffSession(
        session_id="sess-A",
        batch_id="batch-1",
        video_path=None,
        segments=good_cues,
        cues=good_cues,
        dubbed_audio_path=wav,
        audit_summary=summ_ok,
    )
    ok_nav, reason = coord.should_navigate(s1)
    assert ok_nav and reason == "handoff_ok"
    assert coord.TARGET_ROUTE_ID == "review_ai"

    # 2) Phát sự kiện hoàn tất lần 2 (trùng session+batch) -> KHÔNG chuyển lặp
    ok_dup, reason_dup = coord.should_navigate(s1)
    assert not ok_dup and reason_dup == "duplicate_batch"

    # 3) Kết quả đến muộn từ video cũ (stale session) -> BỎ QUA
    s_stale = DubbingHandoffSession(session_id="sess-OLD", batch_id="batch-9", video_path=None, segments=good_cues, cues=good_cues)
    ok_stale, reason_stale = coord.should_navigate(s_stale)
    assert not ok_stale and reason_stale == "stale_session"

    # 4) Lượt bị hủy -> BỎ QUA
    s_cancel = DubbingHandoffSession(session_id="sess-A", batch_id="batch-2", video_path=None, segments=good_cues, cues=good_cues, cancelled=True)
    ok_can, reason_can = coord.should_navigate(s_cancel)
    assert not ok_can and reason_can == "cancelled"

    # 5) Lỗi hoàn toàn (0 câu) -> giữ tại Xử lý AI
    s_fail = DubbingHandoffSession(session_id="sess-A", batch_id="batch-3", video_path=None, segments=[], cues=[])
    ok_fail, reason_fail = coord.should_navigate(s_fail)
    assert not ok_fail and reason_fail == "total_failure_no_data"

    # 6) 46/49 câu đạt + 3 câu lỗi -> VẪN chuyển sang review_ai; chạy lại riêng 1 câu -> cập nhật tại chỗ KHÔNG chuyển tab
    bad_cues = list(good_cues)
    for idx in (6, 20, 44):
        bad_cues[idx] = _MockCue(f"c{idx+1}", idx + 1, idx * 1000, idx * 1000 + 800, f"Src {idx+1}", f"Dịch {idx+1}", audio_path="", error="TTS fail")
    summ_46 = audit_dubbing_cues(bad_cues, video_duration_ms=60000)
    assert summ_46.ok_count == 46 and summ_46.error_count == 3

    s_46 = DubbingHandoffSession(session_id="sess-A", batch_id="batch-46", video_path=None, segments=bad_cues, cues=bad_cues, dubbed_audio_path=wav, audit_summary=summ_46)
    ok_46, r_46 = coord.should_navigate(s_46)
    assert ok_46 and r_46 == "handoff_ok"

    s_retry = DubbingHandoffSession(session_id="sess-A", batch_id="batch-46-retry21", video_path=None, segments=bad_cues, cues=bad_cues, dubbed_audio_path=wav, audit_summary=summ_46, is_partial_retry=True)
    ok_ret, r_ret = coord.should_navigate(s_retry)
    assert not ok_ret and r_ret == "partial_retry_inplace"

