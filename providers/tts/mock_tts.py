from __future__ import annotations

import io
import math
import struct
import time
import wave
from typing import Any

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    ProviderSpec,
    SynthesisOptions,
    VoiceInfo,
)
from providers.tts.base import TTSProvider


class MockTTSProvider(TTSProvider):
    """Adapter TTS giả lập tạo file WAV thật có âm sắc riêng cho từng giọng ở Giai đoạn 1."""

    _VOICE_FREQ = {
        "mock_vi_female_1": 330.0,
        "mock_vi_male_1": 210.0,
        "mock_vi_narrator": 262.0,
        "mock_vi_child": 415.0,
    }

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: Any = None,
        gpu_manager: Any = None,
        config: Any = None,
    ) -> None:
        super().__init__(spec)
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self.config = config

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        latency = round((time.perf_counter() - t0) * 1000, 2)
        return ConnectionCheckResult(
            ok=True,
            status=ConnectionStatus.CONNECTED,
            message="Adapter TTS giả lập sẵn sàng (tạo file WAV thật cục bộ).",
            latency_ms=latency,
        )

    def list_voices(self) -> list[VoiceInfo]:
        return [
            VoiceInfo(
                id="mock_vi_female_1",
                name="Nữ Miền Bắc (Giả lập)",
                language="vi-VN",
                gender="Nữ",
                description="Giọng nữ sáng giả lập để kiểm thử GĐ1.",
                supports_clone=False,
            ),
            VoiceInfo(
                id="mock_vi_male_1",
                name="Nam Trầm (Giả lập)",
                language="vi-VN",
                gender="Nam",
                description="Giọng nam trầm giả lập để kiểm thử GĐ1.",
                supports_clone=True,
            ),
            VoiceInfo(
                id="mock_vi_narrator",
                name="Người Kể Chuyện (Giả lập)",
                language="vi-VN",
                gender="Trung tính",
                description="Giọng dẫn chuyện giả lập.",
                supports_clone=False,
            ),
            VoiceInfo(
                id="mock_vi_child",
                name="Thiếu Niên / Trẻ Em (Giả lập)",
                language="vi-VN",
                gender="Trẻ em",
                description="Giọng cao trẻ trung giả lập.",
                supports_clone=False,
            ),
        ]

    def synthesize(self, text: str, voice_id: str, options: SynthesisOptions) -> tuple[bytes, str]:
        sample_rate = 24000
        # Ước lượng thời lượng thực tế theo độ dài văn bản (~65ms/ký tự) chia tốc độ
        speed = max(0.5, min(2.0, float(options.speed or 1.0)))
        base_sec = max(0.35, min(8.0, (len(text.strip()) * 0.065) / speed))
        num_samples = int(sample_rate * base_sec)

        base_freq = self._VOICE_FREQ.get(voice_id, 280.0)
        # Pitch tính theo bán cung (-6..+6)
        pitch_factor = 2.0 ** (float(options.pitch or 0.0) / 12.0)
        freq = base_freq * pitch_factor

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            fade = min(400, num_samples // 10)
            samples = []
            for i in range(num_samples):
                t = i / sample_rate
                env = 1.0
                if fade > 0:
                    if i < fade:
                        env = i / fade
                    elif i > num_samples - fade:
                        env = (num_samples - i) / fade
                # Sóng mềm tạo cảm giác nhịp âm tiết rõ ràng khi nghe thử
                syllable_mod = 0.65 + 0.35 * math.sin(2.0 * math.pi * 4.5 * t)
                val = math.sin(2.0 * math.pi * freq * t) * 0.25 * env * syllable_mod
                samples.append(int(max(-32767, min(32767, val * 32767))))
            wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))

        return buf.getvalue(), ".wav"
