from __future__ import annotations

import json
import math
import struct
import wave
from pathlib import Path
from typing import Any

import pytest

from core.audio_engine import AudioEngine
from core.dubbing.cue_audit import audit_dubbing_cues
from core.dubbing.engine import SmartDubbingEngine
from core.dubbing.models import DubAudioParams
from core.models import CharacterVoiceConfig, GlossaryEntry, PronounRule, Segment
from core.openai_translation_engine import (
    CINEMATIC_TRANSLATION_SYSTEM_PROMPT,
    OpenAICinematicTranslationEngine,
    OpenAIRoleModelConfig,
    ProjectContextMemory,
    contains_chinese_chars,
    estimate_translation_cost,
    model_capabilities_for,
    validate_translation_batch,
)
from core.subtitle_recovery import (
    detect_uncovered_speech_gaps,
    is_meaningful_short_utterance,
    is_whisper_noise_hallucination,
    merge_and_reindex_segments,
)
from core.tts_cache import TTSCache


def _make_speech_wav(path: Path, total_sec: float, active_spans: list[tuple[float, float]], sr: int = 16000) -> Path:
    n = int(round(total_sec * sr))
    samples = [0] * n
    for s0, s1 in active_spans:
        i0 = max(0, int(round(s0 * sr)))
        i1 = min(n, int(round(s1 * sr)))
        for i in range(i0, i1):
            samples[i] = int(round(9000 * math.sin(2.0 * math.pi * 440.0 * (i / sr))))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{n}h", *samples))
    return path


class _FaultInjectedOpenAIProvider:
    """Provider OpenAI giả lập có kiểm soát lỗi (đảo thứ tự ID, thiếu ID, sót chữ Trung, dịch sai nghĩa) để kiểm thử khả năng phát hiện & khôi phục."""

    SUPPORTS_STRUCTURED_OUTPUTS = True

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.pass2_attempts = 0
        self.review_called = False

    def call_structured_json(
        self,
        *,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        image_data_urls: list[str] | None = None,
    ) -> dict[str, Any]:
        schema_name = (json_schema or {}).get("name", "")
        self.calls.append({"model": model_id, "schema": schema_name, "temperature": temperature})

        if schema_name == "dm_context_analysis":
            return {
                "genre": "ceo_drama",
                "scene_summary": "Cảnh đối đầu căng thẳng giữa tiểu thư và nhân vật chính.",
                "characters": [
                    {
                        "speaker_id": "NV1",
                        "original_name": "陆川",
                        "vietnamese_name": "Lục Xuyên",
                        "nickname": "",
                        "gender": "Nam",
                        "role_title": "Tổng giám đốc",
                        "family_relations": "",
                        "romantic_relations": "",
                        "work_relations": "Cấp trên",
                        "speech_style": "Lạnh lùng, dứt khoát",
                    }
                ],
                "relationships": [
                    {
                        "speaker": "NV1",
                        "listener": "NV2",
                        "self_pronoun": "tôi",
                        "other_pronoun": "cô",
                        "relation_type": "rival",
                        "since_ms": 0,
                        "note": "Đối đầu",
                    }
                ],
                "glossary": [{"source": "陆川", "target": "Lục Xuyên"}],
            }

        if schema_name == "dm_pass2_translate":
            self.pass2_attempts += 1
            # Trích các ID đầu vào từ user_prompt
            m = user_prompt[user_prompt.index("{") :]
            payload = json.loads(m)
            lines = payload["lines_to_translate"]
            if self.pass2_attempts == 1:
                # Lần 1: CỐ TÌNH đảo ngược thứ tự, bỏ sót câu cuối, để chữ Trung ở câu 2, dịch sai nghĩa ở câu 3
                items = []
                for idx, ln in enumerate(reversed(lines[:-1])):
                    cid = ln["id"]
                    if cid == "cue_idx_00002":
                        items.append({
                            "id": cid,
                            "translated_text": "站住 không được chạy",  # Cố tình sót chữ Trung!
                            "dubbing_text": "Đứng lại",
                            "speaker": ln["speaker"],
                            "listener": "NV2",
                            "emotion": "giận dữ",
                            "flags": [],
                        })
                    elif cid == "cue_idx_00003":
                        items.append({
                            "id": cid,
                            "translated_text": "Anh cố tình thắng tôi để dụ đến đây.",  # Cố tình dịch sai nghĩa!
                            "dubbing_text": "Anh cố tình thắng tôi để dụ đến đây.",
                            "speaker": ln["speaker"],
                            "listener": "NV2",
                            "emotion": "nghi ngờ",
                            "flags": ["CONTEXT_SUSPECT"],
                        })
                    else:
                        items.append({
                            "id": cid,
                            "translated_text": f"Bản dịch chuẩn của {cid}.",
                            "dubbing_text": f"Lời đọc gọn của {cid}.",
                            "speaker": ln["speaker"],
                            "listener": "NV2",
                            "emotion": "bình tĩnh",
                            "flags": [],
                        })
                return {"items": items}
            # Lần 2 (Auto-Retry): chỉ nhận đúng các ID lỗi và trả về chuẩn xác
            items = []
            for ln in lines:
                cid = ln["id"]
                items.append({
                    "id": cid,
                    "translated_text": f"Đứng lại đó! ({cid})" if cid == "cue_idx_00002" else f"Đã khôi phục chuẩn ({cid}).",
                    "dubbing_text": "Đứng lại!" if cid == "cue_idx_00002" else f"Khôi phục ({cid}).",
                    "speaker": ln["speaker"],
                    "listener": "NV2",
                    "emotion": "căng thẳng",
                    "flags": [],
                })
            return {"items": items}

        if schema_name == "dm_pass3_polish":
            payload = json.loads(user_prompt)
            items = []
            for it in payload["items_to_polish"]:
                items.append({
                    "id": it["id"],
                    "translated_text": it["draft_translated_text"],
                    "dubbing_text": it["draft_dubbing_text"],
                    "speaker": it["speaker"],
                    "listener": it["listener"],
                    "emotion": "tự nhiên",
                    "flags": [],
                })
            return {"items": items}

        if schema_name == "dm_independent_review":
            self.review_called = True
            payload = json.loads(user_prompt)
            reviews = []
            for it in payload["items_to_review"]:
                cid = it["id"]
                if cid == "cue_idx_00003":
                    reviews.append({
                        "id": cid,
                        "verdict": "revised",
                        "translated_text": "Hắn cố tình dụ tôi đến tận đây!",
                        "dubbing_text": "Hắn cố tình dụ tôi tới đây!",
                        "issue_codes": ["CONTEXT_SUSPECT"],
                        "reason": "Sửa lỗi đồng âm ASR 赢我 -> 引我",
                    })
                else:
                    reviews.append({
                        "id": cid,
                        "verdict": "approved",
                        "translated_text": it["translated_text"],
                        "dubbing_text": it["dubbing_text"],
                        "issue_codes": [],
                        "reason": "",
                    })
            return {"reviews": reviews}

        if schema_name == "dm_pass5_dubbing_fit":
            payload = json.loads(user_prompt)
            it = payload["items"][0]
            return {
                "items": [{
                    "id": it["id"],
                    "translated_text": it["translated_text"],
                    "dubbing_text": "Sao anh làm vậy?",
                    "speaker": "NV1",
                    "listener": "NV2",
                    "emotion": "đau lòng",
                    "flags": [],
                }]
            }
        raise AssertionError(f"Unexpected schema: {schema_name}")


def test_short_utterances_and_vad_gap_recovery(tmp_path):
    """§3.1 & §3.2: Bảo toàn câu thoại ngắn (<1s), không xóa câu lặp khác thời điểm, phát hiện khoảng tiếng nói bị sót."""
    for short_zh in ("嗯", "啊", "喂", "谁", "站住", "等等", "不许", "怎么", "滚", "放开"):
        assert is_meaningful_short_utterance(short_zh), f"Must preserve short utterance: {short_zh}"
        assert not is_whisper_noise_hallucination(short_zh, no_speech_prob=0.55, avg_logprob=-0.6)

    assert is_whisper_noise_hallucination("请不吝点赞 订阅 转发", no_speech_prob=0.4, avg_logprob=-0.3)
    assert is_whisper_noise_hallucination("♪♪♪", no_speech_prob=0.1, avg_logprob=-0.1)

    # Tạo WAV 12s có 3 đoạn tiếng nói: [0.5..2.0s], [4.0..5.8s], [8.5..10.5s]
    wav = _make_speech_wav(tmp_path / "src_16k.wav", 12.0, [(0.5, 2.0), (4.0, 5.8), (8.5, 10.5)])
    # Giả sử ASR chỉ bắt được đoạn đầu -> phải phát hiện 2 khoảng trống bị sót!
    existing = [Segment(index=1, start_ms=500, end_ms=2000, source_text="喂")]
    gaps = detect_uncovered_speech_gaps(wav, existing, video_duration_ms=12000)
    assert len(gaps) == 2
    assert gaps[0].start_ms <= 4200 and gaps[0].end_ms >= 5600
    assert gaps[1].start_ms <= 8700 and gaps[1].end_ms >= 10300

    # Không xóa các câu lặp giống nhau ở thời điểm khác nhau
    merged = merge_and_reindex_segments(
        existing,
        [
            Segment(index=0, start_ms=4100, end_ms=4700, source_text="喂"),
            Segment(index=0, start_ms=8600, end_ms=9100, source_text="喂"),
        ],
        video_duration_ms=12000,
    )
    assert len(merged) == 3
    assert [s.source_text for s in merged] == ["喂", "喂", "喂"]


def test_openai_model_capabilities_and_cost_estimator():
    """§9 & §10: Kiểm tra tương thích tham số model (gpt-4.1 vs gpt-5) và dự tính chi phí chế độ Chuyên sâu."""
    c41 = model_capabilities_for("gpt-4.1")
    assert c41["supports_temperature"] is True
    assert c41["supports_structured_outputs"] is True
    assert c41["supports_vision"] is True

    c5 = model_capabilities_for("gpt-5.4")
    assert c5["is_reasoning"] is True
    assert c5["supports_temperature"] is False
    assert c5["max_tokens_param"] == "max_completion_tokens"
    assert c5["supports_structured_outputs"] is True

    est = estimate_translation_cost(60, quality_mode="deep", model_id="gpt-4.1", use_vision=True)
    assert est["estimated_api_calls"] >= 15
    assert est["estimated_cost_usd"] > 0
    assert "gpt-4.1" in est["summary_vi"]
    assert "Mọi nội dung trong phim" in CINEMATIC_TRANSLATION_SYSTEM_PROMPT


def test_fault_injection_id_mapping_retry_review_and_manual_protection():
    """§3.3, §7, §8, §11, §14, §15: Tiêm lỗi đảo ID, thiếu ID, sót chữ Trung, dịch sai nghĩa & bảo vệ sửa thủ công."""
    segs = [
        Segment(index=1, start_ms=0, end_ms=1500, source_text="怎么，求饶了？", speaker_id="NV1"),
        Segment(index=2, start_ms=1600, end_ms=2200, source_text="站住", speaker_id="NV1"),
        Segment(index=3, start_ms=2400, end_ms=4200, source_text="就是为了赢我到达这边", speaker_id="NV1"),
        Segment(index=4, start_ms=4500, end_ms=6000, source_text="有人没有？", speaker_id="NV2"),
        Segment(
            index=5,
            start_ms=6200,
            end_ms=7800,
            source_text="别动",
            translated_text="Đứng yên đó! (Sửa tay)",
            dubbing_text="Đứng yên!",
            speaker_id="NV2",
            manual_edited=True,
            translate_status="manual",
        ),
    ]

    prov = _FaultInjectedOpenAIProvider()
    mem = ProjectContextMemory()
    mem.merge_user_overrides(
        glossary_entries=[GlossaryEntry(source_term="陆川", target_term="Lục Xuyên (Khóa)")],
        pronoun_rules=[PronounRule(speaker="NV1", listener="NV2", self_pronoun="anh", other_pronoun="em", note="Đã xác nhận")],
    )

    eng = OpenAICinematicTranslationEngine(
        prov,
        role_models=OpenAIRoleModelConfig(translation_model="gpt-4.1", context_model="gpt-4.1", review_model="gpt-4.1"),
        quality_mode="high",
        batch_size=10,
        max_attempts=3,
    )
    report = eng.translate_all(segs, memory=mem)

    # 1. User-confirmed glossary & pronouns KHÔNG bị AI Lượt 1 ghi đè
    assert mem.glossary["陆川"] == "Lục Xuyên (Khóa)"
    assert any(r.speaker == "NV1" and r.self_pronoun == "anh" and r.user_confirmed for r in mem.relationships)

    # 2. Đảo thứ tự ID trong phản hồi API vẫn ánh xạ CHÍNH XÁC từng câu theo stable_id
    assert "cue_idx_00001" in segs[0].translated_text

    # 3. Câu 2 (sót chữ Trung) & Câu 4 (thiếu ID) đã được phát hiện và auto-retry thành công (không chạy lại câu 1)
    assert "cue_idx_00002" in report.retried_ids
    assert "cue_idx_00004" in report.retried_ids
    assert "cue_idx_00001" not in report.retried_ids
    assert not contains_chinese_chars(segs[1].translated_text)
    assert segs[3].translated_text.strip() != ""
    assert report.unresolved_failed_ids == []

    # 4. Câu 3 (dịch sai nghĩa) được Lượt 4 Kiểm duyệt độc lập phát hiện và sửa chuẩn
    assert prov.review_called is True
    assert "cue_idx_00003" in report.revised_by_review_ids
    assert "dụ tôi" in segs[2].translated_text

    # 5. Câu 5 (manual_edited=True) được bảo vệ 100%
    assert segs[4].translated_text == "Đứng yên đó! (Sửa tay)"
    assert report.manual_preserved_count == 1

    # 6. Lượt 5 rút gọn riêng dubbing_text, KHÔNG sửa translated_text
    seg_long = Segment(
        index=6,
        start_ms=8000,
        end_ms=9200,
        source_text="你为什么要这样对我",
        translated_text="Tại sao anh lại đối xử với em như vậy?",
        dubbing_text="Tại sao anh lại đối xử với em như vậy?",
    )
    new_dub = eng.optimize_dubbing_text_for_duration(seg_long, target_ms=1200, actual_ms=2300, memory=mem)
    assert new_dub == "Sao anh làm vậy?"
    assert seg_long.translated_text == "Tại sao anh lại đối xử với em như vậy?"
    assert seg_long.dubbing_text == "Sao anh làm vậy?"


def test_validation_12_checks_and_audit_metrics_ui(tmp_path):
    """§11 & §13: Kiểm tra đủ 12 lỗi availability check, 10 thông số bảng kiểm định thực tế và chặn báo giả 100%."""
    segs = [
        Segment(index=1, start_ms=0, end_ms=1500, source_text="你好", translated_text="Xin chào", dubbing_text="Xin chào"),
        Segment(index=2, start_ms=1600, end_ms=3000, source_text="你是谁", translated_text="", dubbing_text=""),
        Segment(index=3, start_ms=3100, end_ms=4500, source_text="走开", translated_text="走开 đi", dubbing_text="走开"),
        Segment(index=4, start_ms=4600, end_ms=6000, source_text="谢谢", translated_text="...", dubbing_text="..."),
    ]
    # Kiểm thử validate_translation_batch với dữ liệu lỗi hỗn hợp
    val = validate_translation_batch(
        segs,
        [
            {"id": "cue_idx_00001", "translated_text": "Xin chào", "dubbing_text": "Xin chào"},
            {"id": "cue_idx_00001", "translated_text": "Trùng ID", "dubbing_text": "Trùng"},
            {"id": "cue_idx_99999", "translated_text": "ID lạ", "dubbing_text": "ID lạ"},
            {"id": "cue_idx_00003", "translated_text": "走开 đi", "dubbing_text": ""},
            {"id": "cue_idx_00004", "translated_text": "...", "dubbing_text": "..."},
        ],
    )
    assert not val.ok
    assert "cue_idx_00002" in val.missing_ids
    assert "cue_idx_00001" in val.duplicate_ids
    assert "cue_idx_99999" in val.unknown_ids
    assert "CHINESE_REMAINING" in val.errors_by_id["cue_idx_00003"]
    assert "MISSING_DUBBING_TEXT" in val.errors_by_id["cue_idx_00003"]
    assert "PUNCTUATION_ONLY" in val.errors_by_id["cue_idx_00004"]

    # Kiểm thử 10 thông số kiểm định thực tế từ audit_dubbing_cues
    wav1 = _make_speech_wav(tmp_path / "dub1.wav", 1.2, [(0.05, 1.15)])
    segs[0].tts_audio_path = str(wav1)
    segs[0].tts_duration_ms = 1200
    segs[0].quality_flags = ["PRONOUN_CHECK"]
    summ = audit_dubbing_cues(segs, video_duration_ms=7000)
    assert summ.total_source_subtitles == 4
    assert summ.missing_translation_count == 1
    assert summ.chinese_remaining_count == 1
    assert summ.pronoun_check_count == 1
    assert summ.valid_audio_count == 1
    assert summ.s1_coverage_pct == 50.0  # 2/4 câu có text không sót chữ Trung (1 + 4)

    # Kiểm thử AIProcessingCard không báo 100% / Sẵn sàng khi còn thiếu bản dịch hoặc còn sót chữ Trung!
    from PySide6.QtWidgets import QApplication
    from ui.widgets.ai_processing_card import AIProcessingCard

    app = QApplication.instance() or QApplication([])
    card = AIProcessingCard()
    assert card.current_quality_mode() == "high"
    assert len(card._qa_action_buttons) == 11
    card.mark_ready_for_editing(total_cues=4, audit_summary=summ, preview_ready=True, preview_msg="OK")
    assert card._ui_state == "partial_error"
    assert card._qa_metric_labels["total_src"].text() == "4"
    assert card._qa_metric_labels["tr_miss"].text() == "1"
    assert card._qa_metric_labels["zh_left"].text() == "1"
    assert card._qa_metric_labels["s1_cov"].text() == "50.0%"


def test_non_retryable_openai_quota_or_auth_aborts_immediately():
    """§11: Không lặp vô hạn khi gặp lỗi API Key, quyền truy cập hoặc hết hạn mức (HTTP 429 no credits)."""
    from providers.translate.openai_compat import OpenAIAPIError

    class _NoCreditsProvider:
        def __init__(self):
            self.calls = 0

        def call_structured_json(self, **kwargs):
            self.calls += 1
            raise OpenAIAPIError(
                "HTTP 429: You have no credits remaining. Add credits to continue using the API.",
                http_status=429,
                retryable=False,
            )

    prov = _NoCreditsProvider()
    eng = OpenAICinematicTranslationEngine(
        prov,
        role_models=OpenAIRoleModelConfig(translation_model="gpt-4.1", context_model="gpt-4.1", review_model="gpt-4.1"),
        quality_mode="high",
        max_attempts=3,
    )
    segs = [Segment(index=1, start_ms=0, end_ms=1500, source_text="站住", speaker_id="NV1")]
    try:
        eng.translate_all(segs)
        assert False, "Expected OpenAIAPIError to abort immediately"
    except OpenAIAPIError as exc:
        assert exc.retryable is False
        assert exc.http_status == 429
    # Pass 1 bắt đầu gọi -> gặp lỗi no credits -> dừng ngay (không retry 3 lần ở Pass 1/Pass 2!)
    assert prov.calls == 1

