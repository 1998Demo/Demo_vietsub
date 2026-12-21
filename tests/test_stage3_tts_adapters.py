from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx

from core.models import ConnectionStatus, ProviderSpec, SynthesisOptions
from core.secret_store import SecretStore
from providers.tts.edge_tts_provider import EdgeTTSProvider
from providers.tts.elevenlabs_provider import ElevenLabsTTSProvider
from providers.tts.piper_provider import PiperTTSProvider


class _MemKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def get_password(self, service: str, key: str) -> str | None:
        return self.data.get((service, key))

    def set_password(self, service: str, key: str, pwd: str) -> None:
        self.data[(service, key)] = pwd

    def delete_password(self, service: str, key: str) -> None:
        self.data.pop((service, key), None)


def test_edge_tts_adapter_sorts_vietnamese_first_and_synthesizes() -> None:
    seen_calls: list[dict] = []

    class _FakeCommunicate:
        def __init__(self, text: str, voice: str, rate: str, pitch: str) -> None:
            seen_calls.append({"text": text, "voice": voice, "rate": rate, "pitch": pitch})

        async def stream(self):
            yield {"type": "audio", "data": b"ID3-fake-mp3-chunk-1"}
            yield {"type": "audio", "data": b"-chunk-2"}

    async def _fake_list_voices():
        return [
            {"ShortName": "en-US-AriaNeural", "Locale": "en-US", "Gender": "Female", "FriendlyName": "Aria"},
            {"ShortName": "vi-VN-HoaiMyNeural", "Locale": "vi-VN", "Gender": "Female", "FriendlyName": "HoaiMy"},
        ]

    fake_mod = SimpleNamespace(list_voices=_fake_list_voices, Communicate=_FakeCommunicate)
    spec = ProviderSpec(id="edge_tts", name="Edge-TTS", kind="tts", adapter="", implemented=True)
    prov = EdgeTTSProvider(spec=spec, edge_module=fake_mod)

    chk = prov.check_connection()
    assert chk.ok is True
    voices = prov.list_voices()
    assert voices[0].id == "vi-VN-HoaiMyNeural"

    data, ext = prov.synthesize("Xin chào", "vi-VN-HoaiMyNeural", SynthesisOptions(speed=1.2, pitch=2.0))
    assert ext == ".mp3"
    assert data == b"ID3-fake-mp3-chunk-1-chunk-2"
    assert seen_calls[0]["rate"] == "+20%"
    assert seen_calls[0]["pitch"] == "+10Hz"


def test_piper_adapter_scans_onnx_dir(tmp_path: Path) -> None:
    spec = ProviderSpec(id="piper", name="Piper", kind="tts", adapter="", implemented=True, auth_type="local")
    prov = PiperTTSProvider(spec=spec, models_dir=tmp_path)

    # Khi thư mục trống -> báo rõ chưa có model .onnx
    chk_empty = prov.check_connection()
    assert chk_empty.ok is False
    assert chk_empty.status == ConnectionStatus.DISCONNECTED
    assert prov.list_voices() == []

    # Khi có tệp .onnx -> tự động nhận diện
    fake_onnx = tmp_path / "vi_VN-vais1000-medium.onnx"
    fake_onnx.write_bytes(b"placeholder")
    voices = prov.list_voices()
    assert len(voices) == 1
    assert "vi_VN-vais1000-medium" in voices[0].name


def test_elevenlabs_adapter_dynamic_voices_and_models() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("xi-api-key") == "el-test-key"
        if request.url.path == "/v1/voices":
            return httpx.Response(
                200,
                json={
                    "voices": [
                        {
                            "voice_id": "v_123",
                            "name": "Minh",
                            "labels": {"language": "vi", "gender": "male"},
                        }
                    ]
                },
            )
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json=[
                    {
                        "model_id": "eleven_multilingual_v2",
                        "can_do_text_to_speech": True,
                        "languages": [{"language_id": "vi"}],
                    }
                ],
            )
        if request.url.path == "/v1/text-to-speech/v_123":
            return httpx.Response(200, content=b"ID3-elevenlabs-audio")
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    secrets = SecretStore(backend=_MemKeyring())
    secrets.set_secret("elevenlabs", "el-test-key")
    spec = ProviderSpec(id="elevenlabs", name="ElevenLabs", kind="tts", adapter="", implemented=True, auth_type="api_key")
    prov = ElevenLabsTTSProvider(spec=spec, secrets=secrets, http_client=client)

    chk = prov.check_connection()
    assert chk.ok is True
    voices = prov.list_voices()
    assert [v.id for v in voices] == ["v_123"]

    audio, ext = prov.synthesize("Xin chào Hikari", "v_123", SynthesisOptions(speed=1.0))
    assert ext == ".mp3"
    assert audio == b"ID3-elevenlabs-audio"
