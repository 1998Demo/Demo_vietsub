from __future__ import annotations

import json

import httpx

from core.models import ConnectionStatus, GlossaryEntry, ProviderSpec, Segment, TranslateContext
from core.secret_store import SecretStore
from providers.translate.openai import OpenAITranslateProvider


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, pwd: str) -> None:
        self.data[(service, key)] = pwd

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


def test_openai_adapter_dynamic_models_and_translate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer sk-openai-test"
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={
                    "data": [
                        {"id": "gpt-4.1-mini"},
                        {"id": "text-embedding-3-small"},
                        {"id": "whisper-1"},
                    ]
                },
            )
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode("utf-8"))
            assert body["response_format"] == {"type": "json_object"}
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": json.dumps({"translations": ["Xin chào", "Tạm biệt"]})}}
                    ]
                },
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("openai", "sk-openai-test")
    spec = ProviderSpec(id="openai", name="OpenAI API", kind="translate", adapter="", implemented=True, auth_type="api_key")
    prov = OpenAITranslateProvider(spec=spec, secrets=secrets, http_client=client)

    chk = prov.check_connection()
    assert chk.ok is True
    assert chk.status == ConnectionStatus.CONNECTED
    assert [m.id for m in prov.list_models()] == ["gpt-4.1-mini"]

    segs = [
        Segment(index=1, start_ms=0, end_ms=1000, source_text="Hello"),
        Segment(index=2, start_ms=1000, end_ms=2000, source_text="Goodbye"),
    ]
    out = prov.translate(segs, TranslateContext(model="gpt-4.1-mini"), [GlossaryEntry("Hi", "Chào")])
    assert out == ["Xin chào", "Tạm biệt"]
