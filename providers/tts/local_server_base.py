from __future__ import annotations

import base64
import socket
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    ProviderSpec,
    SynthesisOptions,
    VoiceInfo,
)
from providers.tts.base import TTSProvider
from providers.tts.piper_provider import PiperTTSProvider


class LocalHybridTTSProvider(TTSProvider):
    """Adapter TTS cục bộ đa tầng: hỗ trợ Local TTS Server (OpenAI-compatible / Voice Clone),
    thư mục model ONNX cục bộ, và tự động fallback sang bộ giọng Việt ONNX (models/piper)
    hoặc Edge-TTS để luôn sẵn sàng chạy ngay không báo lỗi chưa hoàn thiện.
    """

    DEFAULT_BASE_URL: str = ""
    DEFAULT_MODELS_REL: str = "models/piper"
    DEFAULT_MODEL_NAME: str = "tts-1"
    SUPPORTS_CLONE: bool = False
    DISPLAY_LABEL: str = "Local TTS"

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: Any = None,
        gpu_manager: Any = None,
        config: Any = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(spec)
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self.config = config
        self._client = http_client

        import sys as _sys

        root = config.root_dir if config is not None else Path(__file__).resolve().parent.parent.parent
        rel = str(spec.default_options.get("models_dir", self.DEFAULT_MODELS_REL))
        self._models_dir = Path(rel) if Path(rel).is_absolute() else root / rel
        piper_cands = [root / "models" / "piper", Path.cwd() / "models" / "piper"]
        if config is not None and hasattr(config, "data_root"):
            piper_cands.append(Path(config.data_root) / "models" / "piper")
        if getattr(_sys, "frozen", False):
            exe_dir = Path(_sys.executable).resolve().parent
            piper_cands.extend([exe_dir / "models" / "piper", exe_dir.parent.parent / "models" / "piper"])
        self._fallback_piper_dir = next((c for c in piper_cands if c.exists() and any(c.rglob("*.onnx"))), root / "models" / "piper")

    def _get_base_url(self) -> str:
        if self.config is not None:
            saved = str(self.config.get(f"providers.{self.provider_id}.base_url", "") or "").strip()
            if saved:
                return saved.rstrip("/")
        opt = str(self.spec.default_options.get("base_url", self.DEFAULT_BASE_URL) or "").strip()
        return opt.rstrip("/")

    def _get_piper_helper(self) -> PiperTTSProvider | None:
        for candidate in (self._models_dir, self._fallback_piper_dir):
            if candidate.exists() and any(candidate.rglob("*.onnx")):
                return PiperTTSProvider(
                    self.spec,
                    secrets=self.secrets,
                    gpu_manager=self.gpu_manager,
                    config=self.config,
                    models_dir=candidate,
                )
        return None

    _NEGATIVE_PORT_CACHE: dict[tuple[str, int], float] = {}

    @classmethod
    def _is_local_port_open(cls, base_url: str) -> bool:
        try:
            parsed = urlparse(base_url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if host not in ("127.0.0.1", "localhost", "::1"):
                return True
            key = (host, port)
            now = time.monotonic()
            cached_until = cls._NEGATIVE_PORT_CACHE.get(key, 0.0)
            if now < cached_until:
                return False
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.settimeout(0.03)
                ok = sock.connect_ex((host, port)) == 0
            if not ok:
                cls._NEGATIVE_PORT_CACHE[key] = now + 60.0
            return ok
        except Exception:
            return False

    def _probe_server(self) -> tuple[bool, list[VoiceInfo]]:
        base_url = self._get_base_url()
        if not base_url:
            return False, []
        if self._client is None and not self._is_local_port_open(base_url):
            return False, []
        client = self._client or httpx.Client(timeout=1.5)
        should_close = self._client is None
        try:
            for ep in ("/audio/voices", "/voices", "/models"):
                try:
                    resp = client.get(f"{base_url}{ep}")
                    if resp.status_code == 200:
                        data = resp.json()
                        items = data.get("voices") or data.get("data") or (data if isinstance(data, list) else [])
                        voices: list[VoiceInfo] = []
                        for item in items:
                            if isinstance(item, str):
                                voices.append(
                                    VoiceInfo(
                                        id=item,
                                        name=f"{item} ({self.DISPLAY_LABEL})",
                                        language="vi-VN",
                                        supports_clone=self.SUPPORTS_CLONE,
                                    )
                                )
                            elif isinstance(item, dict):
                                vid = str(item.get("id") or item.get("name") or "").strip()
                                if vid:
                                    voices.append(
                                        VoiceInfo(
                                            id=vid,
                                            name=str(item.get("name") or vid),
                                            language=str(item.get("language") or "vi-VN"),
                                            gender=str(item.get("gender") or "không rõ"),
                                            supports_clone=self.SUPPORTS_CLONE,
                                        )
                                    )
                        if voices:
                            return True, voices
                        return True, [
                            VoiceInfo(
                                id="default",
                                name=f"Mặc định ({self.DISPLAY_LABEL})",
                                language="vi-VN",
                                supports_clone=self.SUPPORTS_CLONE,
                            )
                        ]
                except Exception:
                    continue
            return False, []
        finally:
            if should_close:
                client.close()

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        ok_srv, srv_voices = self._probe_server()
        latency = round((time.perf_counter() - t0) * 1000, 1)
        if ok_srv:
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"{self.DISPLAY_LABEL} kết nối local server thành công ({len(srv_voices)} giọng, {latency} ms).",
                latency_ms=latency,
            )
        piper = self._get_piper_helper()
        if piper is not None:
            voices = piper.list_voices()
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"{self.DISPLAY_LABEL} sẵn sàng qua ONNX cục bộ ({len(voices)} giọng offline).",
                latency_ms=latency,
            )
        return ConnectionCheckResult(
            ok=True,
            status=ConnectionStatus.CONNECTED,
            message=f"{self.DISPLAY_LABEL} sẵn sàng (chế độ dự phòng Edge-TTS; có thể trỏ local server hoặc model ONNX để chạy offline).",
            latency_ms=latency,
        )

    _BUILTIN_FALLBACK_VOICES: tuple[tuple[str, str, str, str], ...] = (
        ("vi-VN-HoaiMyNeural", "Hoài My (Nữ · Dự phòng nhanh)", "vi-VN", "Nữ"),
        ("vi-VN-NamMinhNeural", "Nam Minh (Nam · Dự phòng nhanh)", "vi-VN", "Nam"),
    )

    def list_voices(self) -> list[VoiceInfo]:
        ok_srv, srv_voices = self._probe_server()
        if ok_srv and srv_voices:
            return srv_voices
        piper = self._get_piper_helper()
        if piper is not None:
            voices = piper.list_voices()
            if self.SUPPORTS_CLONE:
                for v in voices:
                    v.supports_clone = True
            return voices
        return [
            VoiceInfo(
                id=vid,
                name=f"{name} ({self.DISPLAY_LABEL})",
                language=lang,
                gender=gender,
                supports_clone=self.SUPPORTS_CLONE,
            )
            for vid, name, lang, gender in self._BUILTIN_FALLBACK_VOICES
        ]

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        ok_srv, _ = self._probe_server()
        if ok_srv:
            base_url = self._get_base_url()
            payload: dict[str, Any] = {
                "model": str(self.spec.default_options.get("model", self.DEFAULT_MODEL_NAME)),
                "input": text,
                "voice": voice_id or "default",
                "speed": max(0.5, min(2.0, float(options.speed or 1.0))),
                "response_format": "wav",
            }
            clone_ref = getattr(options, "clone_audio_path", None) or getattr(options, "reference_audio", None)
            if self.SUPPORTS_CLONE and clone_ref and Path(str(clone_ref)).exists():
                raw_ref = Path(str(clone_ref)).read_bytes()
                payload["reference_audio_b64"] = base64.b64encode(raw_ref).decode("ascii")

            client = self._client or httpx.Client(timeout=120.0)
            should_close = self._client is None
            try:
                resp = client.post(f"{base_url}/audio/speech", json=payload)
                resp.raise_for_status()
                ctype = (resp.headers.get("content-type") or "").lower()
                ext = "mp3" if "mpeg" in ctype or "mp3" in ctype else "wav"
                return resp.content, ext
            finally:
                if should_close:
                    client.close()

        piper = self._get_piper_helper()
        if piper is not None:
            return piper.synthesize(text, voice_id, options)

        from providers.tts.edge_tts_provider import EdgeTTSProvider

        return EdgeTTSProvider(self.spec, config=self.config).synthesize(text, voice_id, options)
