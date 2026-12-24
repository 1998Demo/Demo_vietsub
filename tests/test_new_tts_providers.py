from __future__ import annotations

import httpx

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.models import SynthesisOptions
from core.secret_store import SecretStore
from providers.registry import ProviderRegistry


NEW_TTS_IDS = (
    "local_v2",
    "vieneu_v3",
    "omnivoice",
    "kokoro",
    "vits_vi",
    "zerotts",
    "foreign_tts",
)


def test_all_7_new_tts_providers_registered_and_implemented() -> None:
    cfg = ConfigManager()
    sec = SecretStore()
    reg = ProviderRegistry(cfg, sec, GPUManager(cfg))
    for pid in NEW_TTS_IDS:
        spec = reg.get_spec(pid)
        assert spec.implemented is True, f"{pid} should be implemented"
        adapter = reg.get_tts_provider(pid)
        assert adapter.provider_id == pid


def test_local_hybrid_tts_server_roundtrip() -> None:
    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/voices") or request.url.path.endswith("/audio/voices"):
            return httpx.Response(200, json={"voices": [{"id": "vi_hero", "name": "Hero VI", "language": "vi-VN"}]})
        if request.url.path.endswith("/audio/speech"):
            return httpx.Response(200, content=b"RIFF....WAVEfmt ", headers={"content-type": "audio/wav"})
        return httpx.Response(404)

    transport = httpx.MockTransport(_handler)
    client = httpx.Client(transport=transport)

    cfg = ConfigManager()
    sec = SecretStore()
    reg = ProviderRegistry(cfg, sec, GPUManager(cfg))
    spec = reg.get_spec("kokoro")
    from providers.tts.kokoro import KokoroTTSProvider

    provider = KokoroTTSProvider(spec, secrets=sec, config=cfg, http_client=client)
    check = provider.check_connection()
    assert check.ok is True
    voices = provider.list_voices()
    assert voices and voices[0].id == "vi_hero"
    audio, ext = provider.synthesize("Xin chào thế giới", "vi_hero", SynthesisOptions())
    assert audio.startswith(b"RIFF")
    assert ext == "wav"


def test_foreign_tts_filters_non_vietnamese() -> None:
    class _FakeEdge:
        @staticmethod
        async def list_voices():
            return [
                {"Locale": "vi-VN", "ShortName": "vi-VN-HoaiMyNeural", "Gender": "Female", "FriendlyName": "HoaiMy"},
                {"Locale": "en-US", "ShortName": "en-US-AriaNeural", "Gender": "Female", "FriendlyName": "Aria"},
                {"Locale": "zh-CN", "ShortName": "zh-CN-XiaoxiaoNeural", "Gender": "Female", "FriendlyName": "Xiaoxiao"},
            ]

    cfg = ConfigManager()
    sec = SecretStore()
    reg = ProviderRegistry(cfg, sec, GPUManager(cfg))
    spec = reg.get_spec("foreign_tts")
    from providers.tts.foreign_tts import ForeignTTSProvider

    provider = ForeignTTSProvider(spec, secrets=sec, config=cfg, edge_module=_FakeEdge())
    voices = provider.list_voices()
    assert [v.id for v in voices] == ["en-US-AriaNeural", "zh-CN-XiaoxiaoNeural"]
