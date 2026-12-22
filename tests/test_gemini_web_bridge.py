from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fastapi.testclient import TestClient
from PySide6.QtWidgets import QApplication

from connectors.gemini_web.browser_session import GoogleBrowserSession
from connectors.gemini_web.gemini_web_bridge import (
    GeminiPermissionDeniedError,
    GeminiRateLimitError,
    GeminiTimeoutError,
    GeminiWebBridge,
    GoogleSessionExpiredError,
    clean_gemini_response,
    decode_image_data_url,
    extract_prompt_and_images_from_messages,
)
from connectors.gemini_web.server import create_app
from connectors.gemini_web.test_app import GeminiBridgeTestWindow


class _FakeBridge(GeminiWebBridge):
    """Bridge giả lập để kiểm thử chuẩn OpenAI, thứ tự asyncio.Lock, ảnh base64, lỗi 401/504."""

    def __init__(self, session: GoogleBrowserSession) -> None:
        super().__init__(session)
        self.calls: list[tuple[str, list[str] | None]] = []
        self.mode: str = "ok"

    async def send_prompt(
        self,
        prompt: str,
        image_urls: list[str] | None = None,
        timeout_sec: float | None = None,
    ) -> str:
        async with self._lock:
            self.session.set_busy(True)
            try:
                await asyncio.sleep(0.02)
                self.calls.append((prompt, image_urls))
                if self.mode == "expired":
                    raise GoogleSessionExpiredError("Phiên Google đã hết hạn")
                if self.mode == "forbidden":
                    raise GeminiPermissionDeniedError("Permission denied (403)")
                if self.mode == "rate_limit":
                    raise GeminiRateLimitError("Quota exceeded (429)", retry_after_sec=12.0)
                if self.mode == "timeout":
                    raise GeminiTimeoutError("Quá 120 giây")
                img_note = f" [+{len(image_urls)} ảnh]" if image_urls else ""
                return f"Bản dịch sạch{img_note}: {prompt[:40]}"
            finally:
                self.session.set_busy(False)


def test_clean_response_and_message_extraction(tmp_path: Path) -> None:
    raw = "Model\nXin chào thế giới!\ncontent_copy\nthumb_up\n"
    assert clean_gemini_response(raw) == "Xin chào thế giới!"

    png_1x1 = base64.b64encode(
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    ).decode("ascii")
    data_url = f"data:image/png;base64,{png_1x1}"
    fp = decode_image_data_url(data_url, tmp_path)
    assert fp.is_file() and fp.suffix == ".png"

    prompt, imgs = extract_prompt_and_images_from_messages(
        [
            {"role": "system", "content": "Dịch sang tiếng Việt"},
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": data_url}},
                    {"type": "text", "text": "你好世界"},
                ],
            },
        ]
    )
    assert "Dịch sang tiếng Việt" in prompt and "你好世界" in prompt
    assert len(imgs) == 1 and imgs[0].startswith("data:image/png;base64,")


def test_fastapi_endpoints_openai_format_and_error_codes(tmp_path: Path) -> None:
    session = GoogleBrowserSession(profile_dir=tmp_path / "google_profile")
    bridge = _FakeBridge(session)
    app = create_app(session=session, bridge=bridge)
    client = TestClient(app)

    # 1. GET /api/status
    st = client.get("/api/status")
    assert st.status_code == 200
    body = st.json()
    assert body["browser_running"] is False
    assert body["busy"] is False
    assert "tos_warning" in body

    # 2. POST /v1/chat/completions (text + image_url base64)
    img_b64 = "data:image/png;base64,iVBORw0KGgo="
    res = client.post(
        "/v1/chat/completions",
        json={
            "model": "gemini-web-default",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": img_b64}},
                        {"type": "text", "text": "Dịch câu này sang tiếng Việt"},
                    ],
                }
            ],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["object"] == "chat.completion"
    assert "[+1 ảnh]" in data["choices"][0]["message"]["content"]

    # 3. 401 khi phiên Google hết hạn
    bridge.mode = "expired"
    r401 = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "test"}]})
    assert r401.status_code == 401

    # 3b. 403 khi Permission Denied (không map nhầm sang 502!)
    bridge.mode = "forbidden"
    r403 = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "test"}]})
    assert r403.status_code == 403

    # 3c. 429 khi đạt giới hạn + có header Retry-After
    bridge.mode = "rate_limit"
    r429 = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "test"}]})
    assert r429.status_code == 429
    assert int(r429.headers.get("retry-after", "0")) >= 10

    # 3d. POST /api/verify và GET /api/models
    bridge.mode = "ok"
    v_ok = client.post("/api/verify")
    assert v_ok.status_code == 200 and v_ok.json()["code"] == "ready"
    m_res = client.get("/api/models")
    assert m_res.status_code == 200 and len(m_res.json()["models"]) >= 1

    # 4. 504 khi quá timeout
    bridge.mode = "timeout"
    r504 = client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": "test"}]})
    assert r504.status_code == 504

    # 5. 400 khi messages trống
    bridge.mode = "ok"
    r400 = client.post("/v1/chat/completions", json={"messages": []})
    assert r400.status_code == 400


def test_test_app_window_renders_cleanly() -> None:
    app = QApplication.instance() or QApplication([])
    win = GeminiBridgeTestWindow()
    win._poll_timer.stop()
    win.show()
    app.processEvents()
    assert win.cmb_lang.currentText() == "Tiếng Việt"
    assert win.btn_login.isVisible()
    assert win.btn_send.isVisible()
    win.close()
    win.deleteLater()
    app.processEvents()


def test_gemini_web_registered_in_hvsub_provider_registry() -> None:
    from core.config_manager import ConfigManager
    from core.gpu_manager import GPUManager
    from core.secret_store import SecretStore
    from providers.registry import ProviderRegistry

    cfg = ConfigManager()
    reg = ProviderRegistry(cfg, SecretStore(), GPUManager())
    spec = reg.get_spec("gemini_web")
    assert spec.implemented is True
    assert spec.kind == "translate"
    prov = reg.get_translate_provider("gemini_web")
    models = prov.list_models()
    assert len(models) == 1 and models[0].id == "gemini-web-active"

    # Kiểm tra _build_batch_prompt với đầy đủ TranslateContext / GlossaryEntry / PronounRule thật
    from core.models import GlossaryEntry, PronounRule, Segment, TranslateContext

    segs = [Segment(index=1, start_ms=0, end_ms=1000, source_text="你好")]
    ctx = TranslateContext(
        before_segments=[Segment(index=0, start_ms=0, end_ms=500, source_text="嗨", translated_text="Chào")],
        after_segments=[Segment(index=2, start_ms=1000, end_ms=2000, source_text="再见")],
        pronouns=[PronounRule(speaker="A", listener="B", self_pronoun="ta", other_pronoun="ngươi")],
        target_lang="vi",
    )
    prompt = prov._build_batch_prompt(segs, ctx, [GlossaryEntry(source_term="秦小姐", target_term="Cô Tần")])
    assert "Tiếng Việt" in prompt and "Cô Tần" in prompt and "ta/ngươi" in prompt and "Chào" in prompt


def test_pipeline_no_retry_on_403_autosaves_and_resumes_cleanly() -> None:
    """Kiểm chứng: lô 1 tự lưu, lô 2 gặp 403 dừng ngay (không retry), và tiếp tục dịch không dịch lại lô 1."""
    import pytest
    from core.models import ConnectionCheckResult, ConnectionStatus, ModelInfo, ProviderSpec, Segment
    from core.translate_pipeline import TranslatePipeline
    from providers.translate.base import TranslateProvider
    from providers.translate.gemini_web_adapter import TranslatePermissionError

    class _StepProvider(TranslateProvider):
        def __init__(self) -> None:
            super().__init__(ProviderSpec(id="p", name="p", kind="translate", adapter="x:y"))
            self.calls = 0
            self.fail_on_call = 2

        def check_connection(self) -> ConnectionCheckResult:
            return ConnectionCheckResult(ConnectionStatus.CONNECTED, "ok")

        def list_models(self) -> list[ModelInfo]:
            return [ModelInfo(id="m", name="m")]

        def translate(self, segments, context, glossary) -> list[str]:
            self.calls += 1
            if self.calls == self.fail_on_call:
                raise TranslatePermissionError("Permission denied (HTTP 403)")
            return [f"VI:{s.source_text}" for s in segments]

    segs = [Segment(index=i, start_ms=i * 1000, end_ms=(i + 1) * 1000, source_text=f"L{i}") for i in range(1, 5)]
    saved_ids: list[int] = []
    pipe = TranslatePipeline(batch_size=2, max_retries=2)
    prov = _StepProvider()

    # Lần 1: lô 1 (L1, L2) thành công & tự lưu; lô 2 gặp 403 -> dừng ngay (calls == 2, KHÔNG retry!)
    with pytest.raises(TranslatePermissionError):
        pipe.translate_segments(prov, segs, skip_completed=True, on_batch_saved=lambda bs: saved_ids.extend(s.index for s in bs))
    assert prov.calls == 2
    assert saved_ids == [1, 2]
    assert segs[0].translated_text == "VI:L1" and segs[1].translated_text == "VI:L2"
    assert segs[2].translated_text == "" and segs[3].translated_text == ""

    # Lần 2 (Tiếp tục dịch): bỏ qua L1, L2 đã dịch, chỉ dịch tiếp L3, L4 (chỉ thêm 1 lần gọi!)
    prov.fail_on_call = -1
    pipe.translate_segments(prov, segs, skip_completed=True, on_batch_saved=lambda bs: saved_ids.extend(s.index for s in bs))
    assert prov.calls == 3
    assert [s.translated_text for s in segs] == ["VI:L1", "VI:L2", "VI:L3", "VI:L4"]
