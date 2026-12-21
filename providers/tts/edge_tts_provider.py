from __future__ import annotations

import asyncio
import time
from typing import Any

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    ProviderSpec,
    SynthesisOptions,
    VoiceInfo,
)
from providers.tts.base import TTSProvider


def _run_async(coro: Any) -> Any:
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class EdgeTTSProvider(TTSProvider):
    """Adapter Microsoft Edge-TTS (dùng thư viện chính thức edge-tts).

    - Không hardcode danh sách giọng: tải động từ edge_tts.list_voices(), ưu tiên tiếng Việt lên đầu.
    - Hỗ trợ chỉnh tốc độ (rate %) và cao độ (pitch Hz).
    """

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: Any = None,
        gpu_manager: Any = None,
        config: Any = None,
        edge_module: Any = None,
    ) -> None:
        super().__init__(spec)
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self.config = config
        self._edge = edge_module
        self._cached_voices: list[VoiceInfo] | None = None

    def _get_module(self) -> Any:
        if self._edge is not None:
            return self._edge
        import edge_tts  # type: ignore

        return edge_tts

    @staticmethod
    def _format_rate(speed: float) -> str:
        pct = int(round((max(0.5, min(2.0, float(speed or 1.0))) - 1.0) * 100))
        return f"+{pct}%" if pct >= 0 else f"{pct}%"

    @staticmethod
    def _format_pitch(semitones: float) -> str:
        hz = int(round(float(semitones or 0.0) * 5.0))
        return f"+{hz}Hz" if hz >= 0 else f"{hz}Hz"

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            voices = self.list_voices()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            vi_count = sum(1 for v in voices if v.language.lower().startswith("vi"))
            return ConnectionCheckResult(
                ok=bool(voices),
                status=ConnectionStatus.CONNECTED,
                message=f"Edge-TTS sẵn sàng ({len(voices)} giọng, gồm {vi_count} giọng tiếng Việt, {latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Edge-TTS: {exc}",
            )

    def list_voices(self) -> list[VoiceInfo]:
        if self._cached_voices is not None:
            return list(self._cached_voices)
        edge = self._get_module()
        raw = _run_async(edge.list_voices())
        voices: list[VoiceInfo] = []
        for item in raw:
            locale = str(item.get("Locale", ""))
            short = str(item.get("ShortName", ""))
            gender = str(item.get("Gender", "không rõ"))
            friendly = str(item.get("FriendlyName") or short)
            voices.append(
                VoiceInfo(
                    id=short,
                    name=f"{short} — {friendly}",
                    language=locale,
                    gender="Nữ" if gender.lower() == "female" else ("Nam" if gender.lower() == "male" else gender),
                    supports_clone=False,
                )
            )
        # Ưu tiên giọng tiếng Việt lên đầu danh sách
        voices.sort(key=lambda v: (0 if v.language.lower().startswith("vi") else 1, v.language, v.id))
        self._cached_voices = voices
        return list(voices)

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        edge = self._get_module()
        vid = voice_id.strip()
        if not vid:
            avail = self.list_voices()
            if not avail:
                raise RuntimeError("Không tìm thấy giọng Edge-TTS nào khả dụng.")
            vid = avail[0].id

        rate = self._format_rate(options.speed)
        pitch = self._format_pitch(options.pitch)

        async def _collect() -> bytes:
            comm = edge.Communicate(text=text, voice=vid, rate=rate, pitch=pitch)
            chunks: list[bytes] = []
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    chunks.append(chunk["data"])
            return b"".join(chunks)

        audio_bytes = _run_async(_collect())
        if not audio_bytes:
            raise RuntimeError("Edge-TTS không trả về dữ liệu âm thanh.")
        return audio_bytes, ".mp3"
