from __future__ import annotations

import json

import httpx

from core.gpu_manager import GPUManager
from core.models import (
    ConnectionStatus,
    GlossaryEntry,
    PronounRule,
    ProviderSpec,
    Segment,
    TranslateContext,
)
from core.secret_store import SecretStore
from core.translate_pipeline import TranslatePipeline
from providers.translate.gemini import GeminiTranslateProvider
from providers.translate.google_translate import GoogleTranslateProvider
from providers.translate.ollama import OllamaTranslateProvider


class _MemKeyring:
    def __init__(self, data: dict[tuple[str, str], str] | None = None) -> None:
        self.data = data or {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, pwd: str) -> None:
        self.data[(service, key)] = pwd

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


def test_gemini_adapter_list_models_and_translate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == "test-gemini-key"
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-2.5-flash",
                            "displayName": "Gemini 2.5 Flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/text-embedding-004",
                            "displayName": "Embedding",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        if request.url.path.endswith(":generateContent"):
            body = json.loads(request.content.decode("utf-8"))
            assert body["generationConfig"]["responseMimeType"] == "application/json"
            assert "Ánh Sáng" in body["systemInstruction"]["parts"][0]["text"]
            assert "anh" in body["systemInstruction"]["parts"][0]["text"]
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {"text": json.dumps({"translations": ["Chào Ánh Sáng!", "Hôm nay thế nào?"]})}
                                ]
                            }
                        }
                    ]
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("gemini", "test-gemini-key")
    spec = ProviderSpec(id="gemini", name="Gemini", kind="translate", adapter="", implemented=True, auth_type="api_key")
    prov = GeminiTranslateProvider(spec=spec, secrets=secrets, http_client=client)

    chk = prov.check_connection()
    assert chk.ok is True
    assert chk.status == ConnectionStatus.CONNECTED

    models = prov.list_models()
    assert [m.id for m in models] == ["gemini-2.5-flash"]

    segs = [
        Segment(index=1, start_ms=0, end_ms=1000, source_text="Hello HVSub!"),
        Segment(index=2, start_ms=1000, end_ms=2000, source_text="How are you?"),
    ]
    ctx = TranslateContext(
        model="gemini-2.5-flash",
        pronouns=[PronounRule(speaker="NV1", listener="NV2", self_pronoun="anh", other_pronoun="em")],
    )
    out = prov.translate(segs, ctx, [GlossaryEntry(source_term="HVSub", target_term="Ánh Sáng")])
    assert out == ["Chào Ánh Sáng!", "Hôm nay thế nào?"]


def test_gemini_adapter_missing_key_reports_disconnected() -> None:
    secrets = SecretStore(backend=_MemKeyring())
    spec = ProviderSpec(id="gemini", name="Gemini", kind="translate", adapter="", implemented=True, auth_type="api_key")
    prov = GeminiTranslateProvider(spec=spec, secrets=secrets)
    chk = prov.check_connection()
    assert chk.ok is False
    assert chk.status == ConnectionStatus.DISCONNECTED


def test_ollama_adapter_tags_4gb_and_cpu_mode() -> None:
    seen_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5:7b-instruct-q4_K_M",
                            "details": {"parameter_size": "7.6B", "quantization_level": "Q4_K_M"},
                        },
                        {
                            "name": "llama3.2:3b-instruct-q4_K_M",
                            "details": {"parameter_size": "3.2B", "quantization_level": "Q4_K_M"},
                        },
                    ]
                },
            )
        if request.url.path == "/api/chat":
            payload = json.loads(request.content.decode("utf-8"))
            seen_payloads.append(payload)
            return httpx.Response(
                200,
                json={"message": {"role": "assistant", "content": json.dumps({"translations": ["Xin chào"]})}},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    gpu_mgr = GPUManager(compute_mode="cpu", vram_limit_gb=4.0)
    spec = ProviderSpec(
        id="ollama",
        name="Ollama",
        kind="translate",
        adapter="",
        implemented=True,
        auth_type="local",
        uses_local_gpu=True,
        default_options={"base_url": "http://127.0.0.1:11434"},
    )
    prov = OllamaTranslateProvider(spec=spec, gpu_manager=gpu_mgr, http_client=client)

    chk = prov.check_connection()
    assert chk.ok is True
    models = prov.list_models()
    assert len(models) == 2
    assert "[Khuyên dùng 4GB VRAM]" in models[1].name

    segs = [Segment(index=1, start_ms=0, end_ms=1000, source_text="Hello")]
    out = prov.translate(segs, TranslateContext(model="llama3.2:3b-instruct-q4_K_M"), [])
    assert out == ["Xin chào"]
    assert seen_payloads[0]["options"]["num_gpu"] == 0
    assert seen_payloads[0]["stream"] is False


def test_google_translate_adapter_preserves_glossary_and_line_count() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "clients5.google.com" in str(request.url):
            from urllib.parse import parse_qs

            qs = parse_qs(request.content.decode("utf-8"))
            items = qs.get("q", [])
            return httpx.Response(
                200,
                json=[[x.replace("Hello", "Xin chào").replace("world", "thế giới"), "en"] for x in items],
            )
        q = request.url.params.get("q", "")
        translated = q.replace("Hello", "Xin chào").replace("world", "thế giới")
        return httpx.Response(200, json=[[[translated, q, None, None]]])

    client = httpx.Client(transport=httpx.MockTransport(handler))
    spec = ProviderSpec(id="google_translate", name="Google Translate", kind="translate", adapter="", implemented=True)
    prov = GoogleTranslateProvider(spec=spec, http_client=client)

    segs = [
        Segment(index=1, start_ms=0, end_ms=1000, source_text="Hello HVSub"),
        Segment(index=2, start_ms=1000, end_ms=2000, source_text="Hello world"),
    ]
    pipe = TranslatePipeline(batch_size=2)
    pipe.translate_segments(
        prov,
        segs,
        glossary=[GlossaryEntry(source_term="HVSub", target_term="Ánh Sáng")],
    )
    assert [s.translated_text for s in segs] == ["Xin chào Ánh Sáng", "Xin chào thế giới"]
