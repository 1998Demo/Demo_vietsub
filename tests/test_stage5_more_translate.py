from __future__ import annotations

import json

import httpx
import pytest

from core.models import ProviderSpec, Segment, TranslateContext
from core.secret_store import SecretStore
from providers.translate.anthropic import AnthropicTranslateProvider
from providers.translate.deepseek import DeepSeekTranslateProvider
from providers.translate.grok import GrokTranslateProvider
from providers.translate.openrouter import OpenRouterTranslateProvider
from providers.translate.qwen import QwenTranslateProvider


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, pwd: str) -> None:
        self.data[(service, key)] = pwd

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


def test_anthropic_adapter_models_and_messages() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-api-key") == "sk-ant-test"
        assert request.headers.get("anthropic-version") == "2023-06-01"
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "claude-sonnet-4-5", "display_name": "Claude Sonnet 4.5"}]})
        if request.url.path.endswith("/messages"):
            return httpx.Response(
                200,
                json={"content": [{"type": "text", "text": json.dumps({"translations": ["Xin chào Claude"]})}]},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("anthropic", "sk-ant-test")
    spec = ProviderSpec(id="anthropic", name="Anthropic", kind="translate", adapter="", implemented=True, auth_type="api_key")
    prov = AnthropicTranslateProvider(spec=spec, secrets=secrets, http_client=client)

    assert prov.check_connection().ok is True
    assert [m.id for m in prov.list_models()] == ["claude-sonnet-4-5"]
    out = prov.translate([Segment(1, 0, 1000, "Hello Claude")], TranslateContext(model="claude-sonnet-4-5"), [])
    assert out == ["Xin chào Claude"]


@pytest.mark.parametrize(
    ("pid", "cls", "expected_host", "sample_model"),
    [
        ("deepseek", DeepSeekTranslateProvider, "api.deepseek.com", "deepseek-chat"),
        ("grok", GrokTranslateProvider, "api.x.ai", "grok-3"),
        ("qwen", QwenTranslateProvider, "dashscope-intl.aliyuncs.com", "qwen-plus"),
        ("openrouter", OpenRouterTranslateProvider, "openrouter.ai", "deepseek/deepseek-chat"),
    ],
)
def test_openai_compatible_providers(pid: str, cls, expected_host: str, sample_model: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == expected_host
        assert request.headers.get("Authorization") == f"Bearer key-{pid}"
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": sample_model}]})
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": json.dumps({"translations": ["Đã dịch"]})}}]},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret(pid, f"key-{pid}")
    spec = ProviderSpec(id=pid, name=pid, kind="translate", adapter="", implemented=True, auth_type="api_key")
    prov = cls(spec=spec, secrets=secrets, http_client=client)

    assert prov.check_connection().ok is True
    assert [m.id for m in prov.list_models()] == [sample_model]
    out = prov.translate([Segment(1, 0, 1000, "Hi")], TranslateContext(model=sample_model), [])
    assert out == ["Đã dịch"]
