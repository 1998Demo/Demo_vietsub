from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

import pytest

from core.ai_progress_controller import DMProgressController
from core.audio_engine import AudioEngine
from core.auto_pipeline import PIPELINE_STAGES, AutoPipelineJob, AutoPipelineOrchestrator
from core.dubbing.cue_audit import audit_dubbing_cues
from core.dubbing.models import DubAudioParams
from core.models import CharacterVoiceConfig, Segment
from core.openai_translation_engine import (
    CINEMATIC_TRANSLATION_SYSTEM_PROMPT,
    INDEPENDENT_REVIEW_SYSTEM_PROMPT,
    OpenAICinematicTranslationEngine,
    OpenAIRoleModelConfig,
    ProjectContextMemory,
)
from core.project_isolation import ProjectWorkspace
from core.tts_cache import TTSCache
from core.video_analyzer import analyze_video_deep
from core.video_export_service import ExportOptions, VideoExportService


def _write_wav(path: Path, dur_sec: float, amp: int = 9000, sr: int = 16000) -> Path:
    n = max(1, int(round(dur_sec * sr)))
    samples = [int(round(amp * math.sin(2.0 * math.pi * 440.0 * (i / sr)))) for i in range(n)]
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))
    return path


def test_stage01_deep_video_analysis_and_corrupt_handling(tmp_path):
    """Phần 03 (Công đoạn 01 — Đọc video): thông số chi tiết, 5 trạng thái thực tế, tệp hỏng, phiên cách ly."""
    statuses: list[str] = []
    # Tệp không tồn tại / hỏng
    bad = analyze_video_deep(tmp_path / "missing.mp4", on_status=statuses.append)
    assert bad.corrupted is True
    assert bad.readable is False
    assert "Đang đọc video..." in statuses

    # Tệp thực tế S01E431.mp4 nếu có trên máy
    s431 = Path(r"C:\Users\Admin\Videos\Hongguo\三年期满，困龙出山\S01E431.mp4")
    if s431.is_file():
        st2: list[str] = []
        info = analyze_video_deep(
            s431,
            ffmpeg_path=r"D:\Demo98_Vietsub\bin\ffmpeg.exe",
            workspace_dir=tmp_path / "ws431",
            gpu_available=True,
            on_status=st2.append,
        )
        assert info.readable is True
        assert info.corrupted is False
        assert info.width > 0 and info.height > 0
        assert info.duration_ms > 5000
        assert info.has_audio is True
        assert info.free_temp_disk_bytes > 0
        assert Path(info.thumbnail_path).is_file()
        assert len(info.waveform_peaks) >= 30
        for expected_msg in (
            "Đang đọc video...",
            "Đang kiểm tra luồng âm thanh...",
            "Đang phân tích thông số video...",
            "Đang nhận diện ngôn ngữ...",
            "Đang chuẩn bị dữ liệu AI...",
        ):
            assert expected_msg in st2


def test_stage03_stage04_fault_injection_and_24_rules():
    """Phần 05, 06 & 13: 24 quy tắc System Prompt, đảo 5 ID, 2 câu trống, 5 phân loại kiểm duyệt, bảo vệ sửa tay."""
    assert "YÊU CẦU CHẤT LƯỢNG BẮT BUỘC (24 ĐIỀU)" in CINEMATIC_TRANSLATION_SYSTEM_PROMPT
    assert "PHÂN LOẠI BẮT BUỘC TỪNG CÂU" in INDEPENDENT_REVIEW_SYSTEM_PROMPT

    segs = [
        Segment(index=1, start_ms=0, end_ms=1200, source_text="站住", speaker_id="NV1"),
        Segment(index=2, start_ms=1300, end_ms=2600, source_text="你什么意思？", speaker_id="NV2"),
        Segment(index=3, start_ms=2700, end_ms=4000, source_text="少废话！", speaker_id="NV1"),
        Segment(index=4, start_ms=4100, end_ms=5400, source_text="我才不信呢", speaker_id="NV2"),
        Segment(index=5, start_ms=5500, end_ms=6800, source_text="怎么可能", speaker_id="NV1"),
        Segment(
            index=6,
            start_ms=7000,
            end_ms=8200,
            source_text="别动",
            translated_text="Đứng im đó! (Người dùng sửa)",
            dubbing_text="Đứng im đó!",
            speaker_id="NV1",
            manual_edited=True,
            translate_status="manual",
        ),
    ]

    class _FaultOpenAI:
        SUPPORTS_STRUCTURED_OUTPUTS = True

        def __init__(self) -> None:
            self.tr_calls = 0
            self.rev_calls = 0

        def call_structured_json(self, *, json_schema: dict[str, Any], user_prompt: str, **kwargs) -> dict[str, Any]:
            name = json_schema.get("name", "")
            j_idx = user_prompt.find("{")
            body = json.loads(user_prompt[j_idx:]) if j_idx >= 0 else {}
            if name == "dm_pass1_context":
                return {
                    "genre": "ceo_drama",
                    "scene_summary": "Đối đầu căng thẳng.",
                    "characters": [{"speaker_id": "NV1", "vn_name": "Lục Xuyên", "role": "Tổng giám đốc", "gender": "nam", "speaking_style": "lạnh lùng"}],
                    "relationships": [{"speaker": "NV1", "listener": "NV2", "self_pronoun": "tôi", "other_pronoun": "cô", "note": "căng thẳng"}],
                    "glossary": [],
                }
            if name in ("dm_pass2_translate", "dm_pass3_polish"):
                self.tr_calls += 1
                items = body.get("lines_to_translate") or body.get("items_to_polish") or body.get("items") or []
                out = []
                # Đảo ngược thứ tự 5 câu trả về + cố tình để trống 2 câu ở lần đầu
                for it in reversed(items):
                    cid = it["id"]
                    if self.tr_calls == 1 and cid in ("cue_idx_00002", "cue_idx_00004"):
                        out.append({"id": cid, "translated_text": "", "dubbing_text": "", "speaker": "NV1", "listener": "NV2", "emotion": "", "flags": []})
                    else:
                        out.append({
                            "id": cid,
                            "translated_text": f"Bản dịch tự nhiên {cid}",
                            "dubbing_text": f"Lời đọc gọn {cid}",
                            "speaker": it.get("speaker", "NV1"),
                            "listener": "NV2",
                            "emotion": "căng thẳng",
                            "flags": [],
                        })
                return {"items": out}
            if name == "dm_independent_review":
                self.rev_calls += 1
                revs = []
                for it in body.get("items_to_review") or []:
                    cid = it["id"]
                    if cid == "cue_idx_00003":
                        revs.append({
                            "id": cid,
                            "verdict": "revised",
                            "translated_text": "Bớt nói nhảm đi!",
                            "dubbing_text": "Bớt nói nhảm đi!",
                            "issue_codes": ["CAN_BIEN_TAP"],
                            "reason": "Biên tập tự nhiên hơn.",
                        })
                    else:
                        revs.append({
                            "id": cid,
                            "verdict": "approved",
                            "translated_text": it["translated_text"],
                            "dubbing_text": it["dubbing_text"],
                            "issue_codes": ["DAT"],
                            "reason": "",
                        })
                return {"reviews": revs}
            return {}

    prov = _FaultOpenAI()
    eng = OpenAICinematicTranslationEngine(prov, role_models=OpenAIRoleModelConfig(), quality_mode="high", max_attempts=3)
    mem = ProjectContextMemory()
    # Chạy tách biệt Stage 03 -> Stage 04
    rep3 = eng.translate_all(segs, memory=mem, skip_review=True)
    assert rep3.unresolved_failed_ids == []
    assert "cue_idx_00002" in rep3.retried_ids
    assert "cue_idx_00004" in rep3.retried_ids
    assert segs[0].translated_text.endswith("cue_idx_00001")
    assert segs[5].translated_text == "Đứng im đó! (Người dùng sửa)"

    rep4 = eng.run_stage4_detailed_review(segs, memory=mem)
    assert prov.rev_calls >= 1
    assert rep4["total_source"] == 6
    assert rep4["translated"] == 6
    assert rep4["coverage_pct"] == 100.0
    assert segs[2].translated_text == "Bớt nói nhảm đi!"
    assert segs[2].review_category == "CAN_BIEN_TAP"
    assert segs[0].review_category == "DAT"


def test_stage06_auto_retry_overflow_and_stale_audio_and_preflight(tmp_path):
    """Phần 08, 10 & 13: Tự động sửa câu giọng dài >320ms, giọng rỗng/giọng cũ sai chữ (max 2 lượt) + kiểm tra tiền Render."""
    assert len(PIPELINE_STAGES) == 7
    assert [c for c, _ in PIPELINE_STAGES] == [
        "read_video",
        "extract_sub",
        "translate",
        "review_translation",
        "dubbing",
        "retry_errors",
        "render",
    ]

    ae = AudioEngine(r"D:\Demo98_Vietsub\bin\ffmpeg.exe")
    ws = ProjectWorkspace(
        project_id=1,
        video_id="v_test",
        source_fingerprint="fp1",
        job_id="j1",
        root_dir=tmp_path / "ws",
        audio_dir=tmp_path / "ws" / "audio",
        subtitle_dir=tmp_path / "ws" / "sub",
        translation_dir=tmp_path / "ws" / "tr",
        render_dir=tmp_path / "ws" / "render",
        cache_dir=tmp_path / "ws" / "cache",
    )
    ws.audio_dir.mkdir(parents=True, exist_ok=True)
    ws.subtitle_dir.mkdir(parents=True, exist_ok=True)
    ws.render_dir.mkdir(parents=True, exist_ok=True)

    # Tạo 3 câu: câu 1 OK, câu 2 giọng dài hơn slot 450ms (AUDIO_OVERFLOW), câu 3 giọng cũ không khớp dubbing_text mới (STALE_AUDIO)
    w1 = _write_wav(ws.audio_dir / "dub_0001_NV1.wav", 1.1)
    w2_long = _write_wav(ws.audio_dir / "dub_0002_NV1.wav", 1.85)  # slot 1400ms -> vượt +450ms!
    w3_stale = _write_wav(ws.audio_dir / "dub_0003_NV1.wav", 1.0)

    s1 = Segment(index=1, start_ms=0, end_ms=1300, source_text="你好", translated_text="Xin chào.", dubbing_text="Xin chào.", tts_audio_path=str(w1), tts_duration_ms=1100)
    s1.dubbing_text_hash = s1.compute_dubbing_text_hash()

    s2 = Segment(index=2, start_ms=1500, end_ms=2900, source_text="你怎么这么慢", translated_text="Sao cậu chậm quá vậy?", dubbing_text="Sao cậu chậm quá vậy?", tts_audio_path=str(w2_long), tts_duration_ms=1850)
    s2.dubbing_text_hash = s2.compute_dubbing_text_hash()

    s3 = Segment(index=3, start_ms=3200, end_ms=4600, source_text="快走", translated_text="Đi mau lên!", dubbing_text="Đi mau lên!", tts_audio_path=str(w3_stale), tts_duration_ms=1000)
    s3.dubbing_text_hash = "old_stale_hash"  # Cố tình lệch hash so với dubbing_text mới!

    # Kiểm tra cue_audit bắt đúng cả AUDIO_OVERFLOW (+450ms) và STALE_AUDIO
    pre_audit = audit_dubbing_cues([s1, s2, s3], video_duration_ms=6000, overflow_tolerance_ms=120)
    codes = {it.code for it in pre_audit.issues}
    assert "AUDIO_OVERFLOW" in codes
    assert "STALE_AUDIO" in codes

    # Kiểm tra preflight_render_check CHẶN Render khi còn STALE_AUDIO
    fake_vid = tmp_path / "src.mp4"
    fake_vid.write_bytes(b"0" * 1024)
    svc = VideoExportService(ffmpeg_path=r"D:\Demo98_Vietsub\bin\ffmpeg.exe", ffprobe_path=r"D:\Demo98_Vietsub\bin\ffprobe.exe")
    ok_pre, block_errs, _warns = svc.preflight_render_check(
        ExportOptions(input_video=fake_vid, output_path=tmp_path / "out.mp4"),
        segments=[s1, s2, s3],
        video_duration_ms=6000,
    )
    assert ok_pre is False
    assert any("giọng đọc cũ" in e for e in block_errs)

    # Giả lập provider TTS tạo lại file gọn vừa slot khi Công đoạn 06 chạy sửa lỗi
    class _FastTTS:
        provider_id = "mock"

        def synthesize(self, text: str, voice_id: str, opts: dict | None = None) -> tuple[bytes, str]:
            p = _write_wav(tmp_path / "_synth_tmp.wav", 1.05)
            return p.read_bytes(), ".wav"

    class _Reg:
        config = None
        def get_tts_provider(self, pid: str):
            return _FastTTS()

    orch = AutoPipelineOrchestrator(
        audio_engine=ae,
        video_extractor=None,
        translate_pipeline=None,
        provider_registry=_Reg(),
        cache=TTSCache(tmp_path / "cache"),
    )
    vcfg = CharacterVoiceConfig(speaker_id="NV1", display_name="Test", provider_id="mock", voice_id="v1")
    job = AutoPipelineJob(
        workspace=ws,
        segments=[s1, s2, s3],
        voice_map={"NV1": vcfg},
        audio_params=DubAudioParams(sync_mode="auto_fit"),
        sync_tolerance_ms=120,
    )
    rep6 = orch.ensure_retry_errors(job, max_repair_passes=2)
    assert rep6["passes_run"] >= 1
    assert rep6["auto_fixed_count"] >= 2
    assert rep6["remaining_errors"] == 0
    assert s1.retry_count == 0  # Câu 1 vốn đã Đạt -> KHÔNG chạy lại thừa!
    assert s2.retry_count >= 1
    assert s3.retry_count >= 1
    assert s3.dubbing_text_hash == s3.compute_dubbing_text_hash()


def test_redesigned_7stage_ui_card_and_export_dialog_no_source_field(tmp_path):
    """Phần 10 & 11: Giao diện 7 công đoạn chuẩn ảnh tham chiếu, cấm báo 100% trước Render, bỏ Video nguồn khỏi ExportDialog."""
    from PySide6.QtWidgets import QApplication, QLabel
    from ui.dialogs.export_video_dialog import ExportVideoDialog
    from ui.widgets.ai_processing_card import AIProcessingCard, HOTLINE_BANNER_TEXT, SEVEN_STAGES

    app = QApplication.instance() or QApplication([])

    # 1. ExportVideoDialog KHÔNG chứa trường 'Video nguồn' (§10)
    dlg = ExportVideoDialog(input_video=tmp_path / "demo.mp4", default_out_dir=tmp_path)
    label_texts = [lb.text() for lb in dlg.findChildren(QLabel)]
    assert not any("video nguồn" in t.lower() for t in label_texts)
    assert dlg.cmb_fps.count() >= 6  # Gốc, 24, 25, 30, 50, 60
    assert dlg.cmb_res.count() >= 7  # Gốc, 720p, 1080p, 1440p, 2160p, dọc, tùy chỉnh

    # 2. AIProcessingCard đủ 7 công đoạn, Hotline chuẩn, chặn 100% trước Render, lọc phiên cũ
    card = AIProcessingCard()
    assert card.hotline_banner._text == HOTLINE_BANNER_TEXT
    assert len(SEVEN_STAGES) == 7
    assert list(card._stage_rows.keys()) == [
        "read_video",
        "extract_sub",
        "translate",
        "review_translation",
        "dubbing",
        "retry_errors",
        "render",
    ]
    card.bind_session("video_A", 1)
    assert card.apply_progress_event({"videoId": "video_A", "epoch": 1, "seq": 1, "stage": 2, "mode": "running", "done": 18, "total": 28, "unit": "câu"}) is True
    # Sự kiện đến muộn từ video cũ hoặc epoch cũ bị chặn 100%
    assert card.apply_progress_event({"videoId": "video_OLD", "epoch": 1, "seq": 2, "stage": 2, "mode": "running", "done": 28, "total": 28, "unit": "câu"}) is False
    assert card.apply_progress_event({"videoId": "video_A", "epoch": 0, "seq": 3, "stage": 2, "mode": "running", "done": 28, "total": 28, "unit": "câu"}) is False

    # Sau Stage 06 sẵn sàng chỉnh sửa: Render được mở khóa nhưng vòng KHÔNG báo 100% hoàn tất toàn bộ video
    segs_ok = [Segment(index=1, start_ms=0, end_ms=1500, source_text="你好", translated_text="Xin chào", dubbing_text="Xin chào", tts_audio_path=str(_write_wav(tmp_path / "ok.wav", 1.1)), tts_duration_ms=1100)]
    summ_ok = audit_dubbing_cues(segs_ok, video_duration_ms=3000)
    card.set_video_summary("S01E431.mp4 · 00:55 · 28 câu · 4 vai")
    card.mark_ready_for_editing(total_cues=1, audit_summary=summ_ok, preview_ready=True, preview_msg="OK")
    assert card._render_unlocked is True
    assert card.hbar.value() < 100  # Không báo 100% trước Render (§11.3)

    # Render hoàn tất mới lên 100%
    card.finish_pipeline(ok=True, detail="Hoàn tất Render")
    assert card.hbar.value() == 100
