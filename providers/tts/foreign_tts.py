from __future__ import annotations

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
from providers.tts.edge_tts_provider import EdgeTTSProvider


class ForeignTTSProvider(TTSProvider):
    """Adapter TTS Ngoại ngữ đa ngôn ngữ (Anh, Trung, Nhật, Hàn, Pháp, Đức, Tây Ban Nha, Thái...) qua Neural TTS."""

    _PREFERRED_LANGS = ("en-", "zh-", "ja-", "ko-", "fr-", "de-", "es-", "th-", "ru-")

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: Any = None,
        gpu_manager: Any = None,
        config: Any = None,
        edge_module: Any = None,
    ) -> None:
        super().__init__(spec)
        self._edge_provider = EdgeTTSProvider(
            spec,
            secrets=secrets,
            gpu_manager=gpu_manager,
            config=config,
            edge_module=edge_module,
        )

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            voices = self.list_voices()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=bool(voices),
                status=ConnectionStatus.CONNECTED,
                message=f"TTS Ngoại ngữ sẵn sàng ({len(voices)} giọng đa ngôn ngữ, {latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối TTS Ngoại ngữ: {exc}",
            )

    _BUILTIN_FOREIGN_VOICES: tuple[tuple[str, str, str, str], ...] = (
        ("en-US-AriaNeural", "en-US-AriaNeural — English (US) Female", "en-US", "Nữ"),
        ("en-US-GuyNeural", "en-US-GuyNeural — English (US) Male", "en-US", "Nam"),
        ("zh-CN-XiaoxiaoNeural", "zh-CN-XiaoxiaoNeural — 中文 (女)", "zh-CN", "Nữ"),
        ("zh-CN-YunxiNeural", "zh-CN-YunxiNeural — 中文 (男)", "zh-CN", "Nam"),
        ("ja-JP-NanamiNeural", "ja-JP-NanamiNeural — 日本語 (女)", "ja-JP", "Nữ"),
        ("ko-KR-SunHiNeural", "ko-KR-SunHiNeural — 한국어 (여)", "ko-KR", "Nữ"),
        ("fr-FR-DeniseNeural", "fr-FR-DeniseNeural — Français (F)", "fr-FR", "Nữ"),
        ("de-DE-KatjaNeural", "de-DE-KatjaNeural — Deutsch (F)", "de-DE", "Nữ"),
        ("es-ES-ElviraNeural", "es-ES-ElviraNeural — Español (F)", "es-ES", "Nữ"),
        ("th-TH-PremwadeeNeural", "th-TH-PremwadeeNeural — ไทย (หญิง)", "th-TH", "Nữ"),
    )

    def list_voices(self) -> list[VoiceInfo]:
        # Khi chạy thật (không có mock edge_module) và chưa tải cache -> trả ngay danh sách giọng đa ngôn ngữ để không khóa khởi động UI
        if self._edge_provider._edge is None and self._edge_provider._cached_voices is None:
            return [
                VoiceInfo(id=vid, name=name, language=lang, gender=gender, supports_clone=False)
                for vid, name, lang, gender in self._BUILTIN_FOREIGN_VOICES
            ]
        all_voices = self._edge_provider.list_voices()
        foreign = [v for v in all_voices if not v.language.lower().startswith("vi")]

        def _lang_rank(v: VoiceInfo) -> tuple[int, str, str]:
            low = v.language.lower()
            for idx, pref in enumerate(self._PREFERRED_LANGS):
                if low.startswith(pref):
                    return (idx, low, v.id)
            return (len(self._PREFERRED_LANGS), low, v.id)

        foreign.sort(key=_lang_rank)
        return foreign or all_voices

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        vid = voice_id.strip()
        if not vid:
            avail = self.list_voices()
            vid = avail[0].id if avail else "en-US-AriaNeural"
        return self._edge_provider.synthesize(text, vid, options)
