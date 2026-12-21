from __future__ import annotations

import re
import time
from typing import Any

import httpx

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


class GoogleTranslateProvider(TranslateProvider):
    """Nguồn dịch máy dự phòng Google Translate (không cần API key).

    Dịch từng câu chính xác 1-1 để bảo toàn số dòng và thứ tự, có áp dụng khóa từ điển.
    """

    ENDPOINT = "https://translate.googleapis.com/translate_a/single"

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

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=30.0), True

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            translated = self._translate_one("Hello", source_lang="en", target_lang="vi")
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=bool(translated),
                status=ConnectionStatus.CONNECTED,
                message=f"Google Translate (dự phòng) sẵn sàng ({latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Google Translate: {exc}",
            )

    def list_models(self) -> list[ModelInfo]:
        configured = self.spec.default_options.get("engines")
        if isinstance(configured, list) and configured:
            return [
                ModelInfo(id=str(e.get("id", e)), name=str(e.get("name", e)))
                if isinstance(e, dict)
                else ModelInfo(id=str(e), name=str(e))
                for e in configured
            ]
        return [
            ModelInfo(
                id="google-translate-gtx",
                name="Google Translate (Mặc định dự phòng)",
                description="Dịch máy nhanh từng câu, không cần API key.",
            )
        ]

    def _translate_one(self, text: str, source_lang: str, target_lang: str) -> str:
        if not text.strip():
            return text
        client, should_close = self._client_ctx()
        try:
            resp = client.get(
                self.ENDPOINT,
                params={
                    "client": "gtx",
                    "sl": source_lang or "auto",
                    "tl": target_lang or "vi",
                    "dt": "t",
                    "q": text,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        if isinstance(data, list) and data and isinstance(data[0], list):
            parts = [str(chunk[0]) for chunk in data[0] if isinstance(chunk, list) and chunk and chunk[0] is not None]
            return "".join(parts)
        raise RuntimeError("Định dạng phản hồi Google Translate không hợp lệ.")

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        results: list[str] = []
        for seg in segments:
            # Khóa thuật ngữ bằng token giữ chỗ trước khi gửi dịch máy
            masked = seg.source_text
            placeholders: list[tuple[str, str]] = []
            for idx, entry in enumerate(glossary):
                if not entry.source_term:
                    continue
                token = f"__HIKARI_TERM_{idx}__"
                flags = 0 if entry.case_sensitive else re.IGNORECASE
                if re.search(re.escape(entry.source_term), masked, flags=flags):
                    masked = re.sub(re.escape(entry.source_term), token, masked, flags=flags)
                    placeholders.append((token, entry.target_term))

            translated = self._translate_one(masked, context.source_lang, context.target_lang)
            for token, target_term in placeholders:
                translated = translated.replace(token, target_term)
            results.append(translated)
        return results
