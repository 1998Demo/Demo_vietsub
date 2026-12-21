from __future__ import annotations

import re
import time
from typing import Any

from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    GlossaryEntry,
    ModelInfo,
    ProviderSpec,
    Segment,
    TranslateContext,
)
from providers.translate.base import TranslateProvider


class MockTranslateProvider(TranslateProvider):
    """Adapter Dịch giả lập dùng để chạy thử toàn luồng ở Giai đoạn 1."""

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
            message="Adapter dịch giả lập sẵn sàng (chạy cục bộ, không cần mạng).",
            latency_ms=latency,
        )

    def list_models(self) -> list[ModelInfo]:
        configured = self.spec.default_options.get("models")
        if isinstance(configured, list) and configured:
            return [
                ModelInfo(id=str(m.get("id", m)), name=str(m.get("name", m)))
                if isinstance(m, dict)
                else ModelInfo(id=str(m), name=str(m))
                for m in configured
            ]
        return [
            ModelInfo(
                id="mock-vi-fast",
                name="Mock Dịch Nhanh (GĐ1)",
                description="Mô phỏng dịch nhanh kèm khóa từ điển & ngữ cảnh.",
            ),
            ModelInfo(
                id="mock-vi-drama",
                name="Mock Dịch Phim Ảnh (GĐ1)",
                description="Mô phỏng dịch giữ xưng hô nhân vật.",
            ),
        ]

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        results: list[str] = []
        for seg in segments:
            text = seg.source_text
            for entry in glossary:
                if not entry.source_term:
                    continue
                flags = 0 if entry.case_sensitive else re.IGNORECASE
                text = re.sub(re.escape(entry.source_term), entry.target_term, text, flags=flags)

            # Mô phỏng phản hồi có dấu nhận diện rõ là bản dịch giả lập
            prefix = "[VI-GĐ1]" if context.model != "mock-vi-drama" else "[VI-PHIM]"
            results.append(f"{prefix} {text}")
        return results
