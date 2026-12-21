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

    Gộp nhiều câu trong một yêu cầu HTTP (ngăn bị giới hạn 429 Too Many Requests),
    có cơ chế chờ retry khi gặp 429 và khóa thuật ngữ theo từ điển.
    """

    ENDPOINT = "https://translate.googleapis.com/translate_a/single"
    _BATCH_SEP = "\n‖HVSUB_LINE‖\n"
    _BATCH_SEP_RE = re.compile(r"\s*‖\s*HVSUB_LINE\s*‖\s*", flags=re.IGNORECASE)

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
        return httpx.Client(
            timeout=30.0,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
        ), True

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            client, should_close = self._client_ctx()
            try:
                translated = self._translate_text(client, "Hello", source_lang="en", target_lang="vi")
            finally:
                if should_close:
                    client.close()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=bool(translated),
                status=ConnectionStatus.CONNECTED,
                message=f"Google Translate (dự phòng) sẵn sàng ({latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                return ConnectionCheckResult(
                    ok=False,
                    status=ConnectionStatus.ERROR,
                    message=(
                        "Google Translate miễn phí đang tạm giới hạn tần suất (HTTP 429). "
                        "Hãy đợi 1–2 phút rồi thử lại, hoặc dùng Gemini API / Ollama (dịch phim mượt hơn và không bị chặn 429)."
                    ),
                )
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Google Translate trả mã lỗi HTTP {exc.response.status_code}.",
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
                description="Dịch máy nhanh theo lô, không cần API key.",
            )
        ]

    def _translate_text(
        self,
        client: httpx.Client,
        text: str,
        source_lang: str,
        target_lang: str,
        max_retries: int = 3,
    ) -> str:
        if not text.strip():
            return text
        last_exc: Exception | None = None
        for attempt in range(max_retries):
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
                if resp.status_code == 429 and attempt < max_retries - 1:
                    time.sleep(1.5 * (2**attempt))
                    continue
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, list) and data and isinstance(data[0], list):
                    parts = [
                        str(chunk[0])
                        for chunk in data[0]
                        if isinstance(chunk, list) and chunk and chunk[0] is not None
                    ]
                    return "".join(parts)
                raise RuntimeError("Định dạng phản hồi Google Translate không hợp lệ.")
            except httpx.HTTPStatusError as exc:
                last_exc = exc
                if exc.response.status_code == 429 and attempt < max_retries - 1:
                    time.sleep(1.5 * (2**attempt))
                    continue
                raise
        if last_exc:
            raise last_exc
        raise RuntimeError("Không thể dịch qua Google Translate.")

    @staticmethod
    def _mask_glossary(text: str, glossary: list[GlossaryEntry]) -> tuple[str, list[tuple[str, str]]]:
        masked = text
        placeholders: list[tuple[str, str]] = []
        for idx, entry in enumerate(glossary):
            if not entry.source_term:
                continue
            token = f"__HVSUB_TERM_{idx}__"
            flags = 0 if entry.case_sensitive else re.IGNORECASE
            if re.search(re.escape(entry.source_term), masked, flags=flags):
                masked = re.sub(re.escape(entry.source_term), token, masked, flags=flags)
                placeholders.append((token, entry.target_term))
        return masked, placeholders

    @staticmethod
    def _unmask_glossary(text: str, placeholders: list[tuple[str, str]]) -> str:
        out = text
        for token, target_term in placeholders:
            out = out.replace(token, target_term)
        return out

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        if not segments:
            return []

        masked_items = [self._mask_glossary(seg.source_text, glossary) for seg in segments]
        client, should_close = self._client_ctx()
        try:
            # Thử dịch gộp cả lô trong 1 yêu cầu HTTP để tránh bị 429 Too Many Requests
            joined = self._BATCH_SEP.join(m for m, _ in masked_items)
            if len(segments) > 1 and len(joined) <= 2200:
                translated_joined = self._translate_text(client, joined, context.source_lang, context.target_lang)
                split_parts = self._BATCH_SEP_RE.split(translated_joined.strip())
                if len(split_parts) == len(segments):
                    return [
                        self._unmask_glossary(part.strip(), placeholders)
                        for part, (_, placeholders) in zip(split_parts, masked_items)
                    ]

            # Dự phòng: dịch từng câu có giãn nhịp nhẹ để tránh 429
            results: list[str] = []
            for idx, (masked, placeholders) in enumerate(masked_items):
                if idx > 0 and self._client is None:
                    time.sleep(0.35)
                translated = self._translate_text(client, masked, context.source_lang, context.target_lang)
                results.append(self._unmask_glossary(translated.strip(), placeholders))
            return results
        finally:
            if should_close:
                client.close()
