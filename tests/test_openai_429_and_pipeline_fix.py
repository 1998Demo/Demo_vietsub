from __future__ import annotations

import json
import os
import wave
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from core.audio_engine import AudioEngine
from core.auto_pipeline import AutoPipelineJob, AutoPipelineOrchestrator
from core.hv_tracks import AutoTrackCue, detect_sync_issues
from core.models import CharacterVoiceConfig, ProviderSpec, Segment, SynthesisOptions, VoiceInfo
from core.openai_translation_engine import OpenAICinematicTranslationEngine, OpenAIRoleModelConfig
from core.project_isolation import ProjectWorkspace
from core.tts_cache import TTSCache
from providers.translate.openai_compat import (
    KEY_STATUS_CONNECTED,
    KEY_STATUS_INVALID,
    KEY_STATUS_NO_CREDITS,
    KEY_STATUS_OFFLINE,
    OpenAIAPIError,
    OpenAICompatibleTranslateProvider,
    classify_openai_http_error,
    mask_api_key,
)
from ui.dialogs.ai_api_error_dialog import AIAPIErrorDialog
from ui.widgets.ai_processing_card import AIProcessingCard
from ui.widgets.tracks_timeline import TracksTimelineWidget


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class _FakeSecrets:
    def __init__(self, key: str = "sk-proj-TestKey1234567890ABCD") -> None:
        self.key = key

    def get_secret(self, _pid: str, field: str = "api_key") -> str:
        return self.key


def _make_oai_provider(handler, key: str = "sk-proj-TestKey1234567890ABCD") -> OpenAICompatibleTranslateProvider:
    spec = ProviderSpec(id="openai", name="OpenAI API", kind="translate", auth_type="api_key", adapter="openai", implemented=True)
    prov = OpenAICompatibleTranslateProvider(
        spec,
        secrets=_FakeSecrets(key),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    prov.SUPPORTS_STRUCTURED_OUTPUTS = True
    return prov


def _make_segments(n: int = 34) -> list[Segment]:
    return [
        Segment(
            index=i + 1,
            start_ms=i * 1500,
            end_ms=i * 1500 + 1300,
            source_text=f"第{i + 1}句中文台词测试",
            translated_text="",
            speaker_id=f"NV{(i % 3) + 1}",
        )
        for i in range(n)
    ]


def _write_dummy_wav(path: Path, dur_sec: float = 0.8) -> Path:
    import math
    import struct

    path.parent.mkdir(parents=True, exist_ok=True)
    sr = 16000
    n = int(sr * dur_sec)
    frames = b"".join(struct.pack("<h", int(12000 * math.sin(2.0 * math.pi * 440.0 * i / sr))) for i in range(n))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(frames)
    return path


# TEST 01 & 07 & 08 & 09: Valid API key, missing IDs, out-of-order IDs, Chinese remaining rejected
def test_01_07_08_09_openai_translation_id_matching_and_chinese_guard():
    segs = _make_segments(4)

    def _handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        user_msg = body["messages"][1]["content"]
        if "dm_context_analysis" in json.dumps(body):
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "genre": "modern", "scene_summary": "test", "characters": [], "relationships": [], "glossary": []
            })}}]})
        # Return out-of-order IDs (TEST 08) & valid Vietnamese
        items = [
            {"id": s.stable_id, "translated_text": f"Bản dịch câu {s.index}", "dubbing_text": f"Lời đọc câu {s.index}", "listener": "NV2", "flags": []}
            for s in reversed(segs)
        ]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"items": items})}}]})

    prov = _make_oai_provider(_handler)
    eng = OpenAICinematicTranslationEngine(prov, quality_mode="fast", batch_size=4)
    eng.translate_all(segs, skip_review=True)
    assert [s.translated_text for s in segs] == [f"Bản dịch câu {i + 1}" for i in range(4)]

    # TEST 09: Bản dịch còn chữ Trung bị bác bỏ
    segs_zh = _make_segments(2)

    def _zh_handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        if "dm_context_analysis" in json.dumps(body):
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "genre": "modern", "scene_summary": "test", "characters": [], "relationships": [], "glossary": []
            })}}]})
        items = [{"id": segs_zh[0].stable_id, "translated_text": "还是中文", "dubbing_text": "还是中文", "listener": "", "flags": []}]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"items": items})}}]})

    prov_zh = _make_oai_provider(_zh_handler)
    eng_zh = OpenAICinematicTranslationEngine(prov_zh, quality_mode="fast", batch_size=2, max_attempts=1)
    eng_zh.translate_all(segs_zh, skip_review=True)
    assert segs_zh[0].translate_status == "error"
    assert segs_zh[1].translate_status == "error"  # TEST 07: missing ID flagged


# TEST 02: API Key không hợp lệ (HTTP 401)
def test_02_invalid_api_key_classification_and_health():
    def _h(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"type": "invalid_request_error", "code": "invalid_api_key", "message": "Incorrect API key"}})

    prov = _make_oai_provider(_h, key="sk-invalid-1234567890")
    health = prov.check_api_key_health("gpt-4.1")
    assert health.status_code == KEY_STATUS_INVALID
    assert health.ok is False
    assert "sk-invalid-1234567890" not in health.message_vi
    assert mask_api_key("sk-invalid-1234567890") == "sk-inva****7890"


# TEST 03 & 19: OpenAI API hết credit ngay từ câu đầu tiên -> dừng ngay (chỉ 1 request thật, 0 retry, cầu dao chặn các lời gọi sau!)
def test_03_19_quota_exhausted_first_request_trips_breaker_zero_spam():
    calls = {"n": 0}

    def _h(_req: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            429,
            headers={"x-request-id": "req_test_429_01"},
            json={"error": {"type": "insufficient_quota", "code": "insufficient_quota", "message": "You have no credits remaining."}},
        )

    prov = _make_oai_provider(_h)
    segs = _make_segments(34)
    eng = OpenAICinematicTranslationEngine(prov, quality_mode="high", batch_size=12, max_attempts=3)

    with pytest.raises(OpenAIAPIError) as exc_info:
        eng.translate_all(segs, skip_review=True)

    err = exc_info.value
    assert err.http_status == 429
    assert err.is_quota_exhausted is True
    assert err.retryable is False
    assert err.request_id == "req_test_429_01"
    assert calls["n"] == 1  # ĐÚNG 1 REQUEST DUY NHẤT — KHÔNG RETRY, KHÔNG GỬI 34 CÂU!

    # TEST 19: Gọi tiếp vẫn bị cầu dao chặn tại máy, KHÔNG gửi thêm HTTP request nào!
    with pytest.raises(OpenAIAPIError):
        prov.call_structured_json(model_id="gpt-4.1", system_prompt="s", user_prompt="u2")
    assert calls["n"] == 1
    assert prov.requests_blocked_by_breaker == 1
    assert prov.check_api_key_health().status_code == KEY_STATUS_NO_CREDITS


# TEST 04 & 13: Hết credit GIỮA chừng (12 câu đã dịch -> giữ nguyên 12 câu -> đổi key -> chỉ dịch 22 câu còn lại!)
def test_04_13_quota_midway_preserves_done_cues_and_resumes_only_remaining():
    segs = _make_segments(34)
    state = {"batch_calls": 0, "fail_after": 1, "translated_batches_sent": []}

    def _h(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        if "dm_context_analysis" in json.dumps(body):
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "genre": "modern", "scene_summary": "s", "characters": [], "relationships": [], "glossary": []
            })}}]})
        state["batch_calls"] += 1
        raw_u = body["messages"][1]["content"]
        j_start = raw_u.find("{")
        user_obj = json.loads(raw_u[j_start:]) if j_start >= 0 else {}
        cand_list = (
            user_obj.get("lines_to_translate")
            or user_obj.get("target_lines")
            or user_obj.get("items_to_translate")
            or user_obj.get("items")
            or []
        )
        ids = [x["id"] for x in cand_list if isinstance(x, dict) and x.get("id")]
        state["translated_batches_sent"].append(ids)
        if state["batch_calls"] > state["fail_after"]:
            return httpx.Response(429, json={"error": {"code": "insufficient_quota", "message": "You have no credits remaining."}})
        items = [{"id": cid, "translated_text": f"Dịch {cid}", "dubbing_text": f"Đọc {cid}", "listener": "", "flags": []} for cid in ids]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"items": items})}}]})

    secrets = _FakeSecrets("sk-old-empty-key-11111111")
    spec = ProviderSpec(id="openai", name="OpenAI API", kind="translate", auth_type="api_key", adapter="openai", implemented=True)
    prov = OpenAICompatibleTranslateProvider(spec, secrets=secrets, http_client=httpx.Client(transport=httpx.MockTransport(_h)))
    prov.SUPPORTS_STRUCTURED_OUTPUTS = True

    eng = OpenAICinematicTranslationEngine(prov, quality_mode="fast", batch_size=12, max_attempts=3)
    with pytest.raises(OpenAIAPIError):
        eng.translate_all(segs, skip_review=True)

    # 12 câu đầu tiên ĐƯỢC GIỮ NGUYÊN, 22 câu sau chờ API
    done_first = [s for s in segs if (s.translated_text or "").strip()]
    assert len(done_first) == 12

    # TEST 13: Thay API Key mới -> tự mở cầu dao -> CHỈ gửi 22 câu chưa dịch (không dịch lại 12 câu cũ!)
    secrets.key = "sk-new-funded-key-22222222"
    state["fail_after"] = 99
    state["translated_batches_sent"].clear()
    remaining_idx = [i for i, s in enumerate(segs) if not (s.translated_text or "").strip()]
    assert len(remaining_idx) == 22

    eng.translate_all(segs, indices=remaining_idx, skip_review=True)
    sent_ids_on_resume = [cid for b in state["translated_batches_sent"] for cid in b]
    assert len(sent_ids_on_resume) == 22
    assert all((s.translated_text or "").strip() for s in segs)


# TEST 05: HTTP 429 do Rate Limit (Case B) -> tôn trọng Retry-After & thành công sau retry
def test_05_rate_limit_429_respects_retry_after_and_succeeds():
    rk_a, ret_a = classify_openai_http_error(http_status=429, error_type="insufficient_quota", error_code="insufficient_quota", error_message="You have no credits remaining.")
    rk_b, ret_b = classify_openai_http_error(http_status=429, error_type="tokens", error_code="rate_limit_exceeded", error_message="Rate limit reached for gpt-4.1", retry_after_sec=0.1)
    rk_c, ret_c = classify_openai_http_error(http_status=429, error_type="", error_code="", error_message="mystery 429")
    assert (rk_a, ret_a) == ("quota_exhausted", False)
    assert (rk_b, ret_b) == ("rate_limit", True)
    assert (rk_c, ret_c) == ("unknown_429", False)

    calls = {"n": 0}
    segs = _make_segments(2)

    def _h(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        if "dm_context_analysis" in json.dumps(body):
            return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
                "genre": "modern", "scene_summary": "s", "characters": [], "relationships": [], "glossary": []
            })}}]})
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0.05"}, json={"error": {"code": "rate_limit_exceeded", "message": "Rate limit reached"}})
        items = [{"id": s.stable_id, "translated_text": f"OK {s.index}", "dubbing_text": f"OK {s.index}", "listener": "", "flags": []} for s in segs]
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({"items": items})}}]})

    prov = _make_oai_provider(_h)
    eng = OpenAICinematicTranslationEngine(prov, quality_mode="fast", batch_size=2, max_attempts=3)
    eng.translate_all(segs, skip_review=True)
    assert calls["n"] == 2
    assert segs[0].translated_text == "OK 1"


# TEST 06: Mất Internet giữa chừng -> phân loại network / OFFLINE không treo
def test_06_network_offline_error():
    def _h(_req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("No internet connection")

    prov = _make_oai_provider(_h)
    assert prov.check_api_key_health().status_code == KEY_STATUS_OFFLINE
    with pytest.raises(OpenAIAPIError) as exc_info:
        prov.call_structured_json(model_id="gpt-4.1", system_prompt="s", user_prompt="u")
    assert exc_info.value.rate_kind == "network"


# TEST 10 & 11 & 12: Đã có bản dịch tiếng Việt + OpenAI hết credit -> TTS cục bộ (Piper/Kokoro/VieNeu) chạy 0 request OpenAI!
def test_10_11_12_local_tts_runs_without_openai_calls_even_when_quota_exhausted(tmp_path):
    oai_calls = {"n": 0}

    def _fail_oai(_req: httpx.Request) -> httpx.Response:
        oai_calls["n"] += 1
        return httpx.Response(429, json={"error": {"code": "insufficient_quota", "message": "You have no credits remaining."}})

    oai_prov = _make_oai_provider(_fail_oai)
    # Giả lập OpenAI đang hết credit
    with pytest.raises(OpenAIAPIError):
        oai_prov.call_structured_json(model_id="gpt-4.1", system_prompt="s", user_prompt="u")
    assert oai_calls["n"] == 1

    class _FakeLocalTTS:
        def __init__(self, pid: str):
            self.provider_id = pid

        def list_voices(self):
            return [VoiceInfo(id="ngochuyen1-ngoc_huyen", name="Ngọc Huyền Local", language="vi")]

        def synthesize(self, text: str, voice_id: str, options: SynthesisOptions | None = None) -> tuple[bytes, str]:
            wav_p = _write_dummy_wav(tmp_path / f"{self.provider_id}_tmp.wav", dur_sec=0.7)
            return wav_p.read_bytes(), ".wav"

    class _FakeRegistry:
        config = None

        def get_translate_provider(self, pid: str):
            return oai_prov

        def get_tts_provider(self, pid: str):
            return _FakeLocalTTS(pid)

    for idx_e, engine_pid in enumerate(("piper", "kokoro", "vieneu_v3"), 1):
        ws = ProjectWorkspace.create(tmp_path / engine_pid, idx_e, f"vid_{engine_pid}")
        segs = [
            Segment(index=1, start_ms=0, end_ms=1200, source_text="你好", translated_text="Xin chào bạn", dubbing_text="Xin chào bạn", speaker_id="NV1"),
            Segment(index=2, start_ms=1300, end_ms=2600, source_text="再见", translated_text="Hẹn gặp lại nhé", dubbing_text="Hẹn gặp lại nhé", speaker_id="NV1"),
        ]
        job = AutoPipelineJob(
            workspace=ws,
            segments=segs,
            translate_provider_id="openai",
            voice_map={"NV1": CharacterVoiceConfig(speaker_id="NV1", display_name="Local", provider_id=engine_pid, voice_id="ngochuyen1-ngoc_huyen")},
        )
        ff_bin = Path(r"D:\Demo98_Vietsub\bin\ffmpeg.exe")
        orch = AutoPipelineOrchestrator(
            provider_registry=_FakeRegistry(),
            audio_engine=AudioEngine(str(ff_bin) if ff_bin.is_file() else "ffmpeg"),
            cache=TTSCache(tmp_path / f"cache_{engine_pid}"),
            video_extractor=None,
            translate_pipeline=None,
        )
        orch.ensure_tts_audio(job)
        assert all(s.tts_audio_path and Path(s.tts_audio_path).is_file() for s in segs)
    # ZERO lời gọi OpenAI thêm trong suốt bước tạo giọng cục bộ!
    assert oai_calls["n"] == 1


# TEST 14, 16, 17, 18 + S1/S2 separation + No false-green stages + No false 34 sync warnings
def test_14_16_17_18_ui_sync_no_false_green_s1_s2_separation_and_dedup_dialog(qapp):
    # 1. AIProcessingCard: tên video & số câu đồng bộ, KHÔNG tự tích xanh bước trước
    card = AIProcessingCard()
    card.set_video_context("S01E364.mp4", duration_ms=54_000, cue_count=34, speaker_count=3)
    assert card.lbl_video_name.text() == "S01E364.mp4"
    assert "00:54" in card.lbl_video_stats.text()
    assert "34 câu" in card.lbl_video_stats.text()

    card.start_pipeline(34)
    # Báo bước 5 đang chạy khi bước 3 & 4 chưa 'done' -> KHÔNG được tự biến bước 3 & 4 thành 'done'!
    card.set_stage_status(4, "running", 60, "Đang tạo giọng 0/34")
    assert card._step_states["translate"] != "done"
    assert card._step_states["review_translation"] != "done"

    card.pause_for_api_error("Tạm dừng – OpenAI API không đủ hạn mức.", stage_code="translate", is_quota=True, done_count=12, total_count=34)
    assert card._running is False
    assert card._step_states["translate"] == "paused"

    # 2. S1 vs S2 separation & Track A1 preservation (TEST 17)
    tl = TracksTimelineWidget()
    cue_untr = AutoTrackCue(cue_id="c1", video_id="v1", index=1, sub_start_ms=0, sub_end_ms=1200, source_text="这是中文", translated_text="")
    clip_s2 = tl.upsert_subtitle_cue(cue_untr)
    assert clip_s2.label == "[Chưa dịch]"  # KHÔNG sao chép chữ Trung vào S2!
    assert any(tr.track_id == "DUB_AI" for tr in tl.tracks)  # Track A1 luôn tồn tại!

    # 3. 34 câu chưa tạo giọng -> KHÔNG báo 34 cảnh báo lệch đồng bộ!
    cues_34 = [
        AutoTrackCue(cue_id=f"c{i}", video_id="v1", index=i + 1, sub_start_ms=i * 1500, sub_end_ms=i * 1500 + 1200, source_text="中文", translated_text=f"Bản dịch {i}")
        for i in range(34)
    ]
    issues = detect_sync_issues(cues_34, video_duration_ms=54_000)
    real_sync = [it for it in issues if it.code in ("overlap", "tts_longer_than_sub", "exceeds_video", "missing_audio_file")]
    waiting_tts = [it for it in issues if it.code in ("missing_tts", "waiting_tts")]
    assert len(real_sync) == 0
    assert len(waiting_tts) == 34

    # 4. TEST 18: Không mở nhiều hộp thoại lỗi trùng lặp cho cùng phiên & cùng lỗi hạn mức
    d1 = AIAPIErrorDialog.show_deduplicated(
        None, session_key="sess-364", provider_name="OpenAI API", model_id="gpt-4.1",
        error_code="HTTP 429", rate_kind="quota_exhausted", stage_label="03 · Dịch",
        completed_count=0, pending_count=34, summary_vi="Hết credit", technical_detail="sk-proj-SECRET12345678901234",
    )
    d2 = AIAPIErrorDialog.show_deduplicated(
        None, session_key="sess-364", provider_name="OpenAI API", model_id="gpt-4.1",
        error_code="HTTP 429", rate_kind="quota_exhausted", stage_label="03 · Dịch",
        completed_count=0, pending_count=34, summary_vi="Hết credit", technical_detail="sk-proj-SECRET12345678901234",
    )
    assert d1 is d2
    assert "sk-proj-SECRET" not in d1.txt_tech.toPlainText()
    d1.close()
