from __future__ import annotations

import httpx

from core.models import ProviderSpec, SynthesisOptions
from core.secret_store import SecretStore
from providers.tts.fpt_ai import FptAiTTSProvider
from providers.tts.google_tts import GoogleTTSProvider
from providers.tts.minimax import MiniMaxTTSProvider
from providers.tts.vbee import VbeeTTSProvider
from providers.tts.zalo_ai import ZaloAiTTSProvider


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, pwd: str) -> None:
        self.data[(service, key)] = pwd

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


def test_google_tts_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params.get("tl") == "vi"
        return httpx.Response(200, content=b"ID3-gtts")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    spec = ProviderSpec(id="google_tts", name="Google TTS", kind="tts", adapter="", implemented=True)
    prov = GoogleTTSProvider(spec=spec, http_client=client)
    assert prov.check_connection().ok is True
    audio, ext = prov.synthesize("Xin chào Hikari", "vi", SynthesisOptions())
    assert ext == ".mp3"
    assert audio == b"ID3-gtts"


def test_fpt_ai_tts_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert request.headers.get("api_key") == "fpt-key"
            return httpx.Response(200, json={"error": 0, "async": "https://cdn.fpt.ai/audio.mp3"})
        return httpx.Response(200, content=b"ID3-fpt-audio")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("fpt_ai", "fpt-key")
    spec = ProviderSpec(id="fpt_ai", name="FPT.AI", kind="tts", adapter="", implemented=True, auth_type="api_key")
    prov = FptAiTTSProvider(spec=spec, secrets=secrets, http_client=client)
    audio, ext = prov.synthesize("Xin chào FPT", "banmai", SynthesisOptions(speed=1.1))
    assert ext == ".mp3"
    assert audio == b"ID3-fpt-audio"


def test_zalo_ai_tts_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            assert request.headers.get("apikey") == "zalo-key"
            return httpx.Response(200, json={"error_code": 0, "data": {"url": "https://cdn.zalo.ai/a.mp3"}})
        return httpx.Response(200, content=b"ID3-zalo-audio")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("zalo_ai", "zalo-key")
    spec = ProviderSpec(id="zalo_ai", name="Zalo AI", kind="tts", adapter="", implemented=True, auth_type="api_key")
    prov = ZaloAiTTSProvider(spec=spec, secrets=secrets, http_client=client)
    audio, ext = prov.synthesize("Xin chào Zalo", "3", SynthesisOptions(speed=1.0))
    assert ext == ".mp3"
    assert audio == b"ID3-zalo-audio"


def test_vbee_tts_adapter() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/voices"):
            assert request.headers.get("App-ID") == "app123"
            assert request.headers.get("Authorization") == "Bearer jwt456"
            return httpx.Response(
                200,
                json={"status": 1, "result": {"voices": [{"code": "hn_female_1", "name": "Ngọc Huyền", "language_code": "vi-VN"}]}},
            )
        if request.url.path.endswith("/tts"):
            return httpx.Response(200, json={"status": 1, "result": {"audio_link": "https://cdn.vbee.vn/out.mp3"}})
        return httpx.Response(200, content=b"ID3-vbee-audio")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("vbee", "app123|jwt456")
    spec = ProviderSpec(id="vbee", name="Vbee", kind="tts", adapter="", implemented=True, auth_type="api_key")
    prov = VbeeTTSProvider(spec=spec, secrets=secrets, http_client=client)
    assert [v.id for v in prov.list_voices()] == ["hn_female_1"]
    audio, ext = prov.synthesize("Xin chào Vbee", "hn_female_1", SynthesisOptions())
    assert ext == ".mp3"
    assert audio == b"ID3-vbee-audio"


def test_minimax_tts_adapter() -> None:
    raw_mp3 = b"ID3-minimax-audio"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer mm-key"
        if request.url.path.endswith("/get_voice"):
            return httpx.Response(200, json={"system_voice": [{"voice_id": "v_mm_1", "voice_name": "MiniMax 1"}]})
        if request.url.path.endswith("/t2a_v2"):
            return httpx.Response(
                200,
                json={"base_resp": {"status_code": 0}, "data": {"audio": raw_mp3.hex()}},
            )
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("minimax", "mm-key")
    spec = ProviderSpec(
        id="minimax",
        name="MiniMax",
        kind="tts",
        adapter="",
        implemented=True,
        auth_type="api_key",
        default_options={"model": "speech-2.8-hd"},
    )
    prov = MiniMaxTTSProvider(spec=spec, secrets=secrets, http_client=client)
    assert [v.id for v in prov.list_voices()] == ["v_mm_1"]
    audio, ext = prov.synthesize("Xin chào MiniMax", "v_mm_1", SynthesisOptions())
    assert ext == ".mp3"
    assert audio == raw_mp3
