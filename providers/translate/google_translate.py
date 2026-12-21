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

    Ưu tiên endpoint batch POST `clients5.google.com/translate_a/t` (trả mảng 1-1 chính xác từng dòng,
    hạn chế tối đa lỗi 429), tự động dự phòng sang `translate.googleapis.com/translate_a/single`.
    """

    BATCH_ENDPOINT = "https://clients5.google.com/translate_a/t"
    FALLBACK_ENDPOINT = "https://translate.googleapis.com/translate_a/single"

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
                out = self._translate_batch_clients5(client, ["Hello"], source_lang="en", target_lang="vi")
            finally:
                if should_close:
                    client.close()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=bool(out and out[0]),
                status=ConnectionStatus.CONNECTED,
                message=f"Google Translate sẵn sàng ({latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 429:
                return ConnectionCheckResult(
                    ok=False,
                    status=ConnectionStatus.ERROR,
                    message=(
                        "Google Translate miễn phí đang tạm giới hạn tần suất (HTTP 429). "
                        "Hãy đợi 1–2 phút rồi thử lại hoặc dùng Gemini API / Ollama."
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
                id="google-translate-batch",
                name="Google Translate (Dịch theo lô · Không cần key)",
                description="Dịch máy nhanh theo lô mảng 1-1, không cần API key.",
            )
        ]

    def _translate_batch_clients5(
        self,
        client: httpx.Client,
        texts: list[str],
        source_lang: str,
        target_lang: str,
    ) -> list[str]:
        resp = client.post(
            self.BATCH_ENDPOINT,
            params={
                "client": "dict-chrome-ex",
                "sl": source_lang or "auto",
                "tl": target_lang or "vi",
            },
            data={"q": texts},
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and len(data) == len(texts):
            results: list[str] = []
            for item in data:
                if isinstance(item, list) and item:
                    results.append(str(item[0]))
                else:
                    results.append(str(item))
            return results
        raise RuntimeError("Định dạng phản hồi Google Translate batch không hợp lệ.")

    def _translate_one_fallback(
        self,
        client: httpx.Client,
        text: str,
        source_lang: str,
        target_lang: str,
    ) -> str:
        if not text.strip():
            return text
        resp = client.get(
            self.FALLBACK_ENDPOINT,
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
        if isinstance(data, list) and data and isinstance(data[0], list):
            parts = [
                str(chunk[0])
                for chunk in data[0]
                if isinstance(chunk, list) and chunk and chunk[0] is not None
            ]
            return "".join(parts)
        raise RuntimeError("Định dạng phản hồi Google Translate dự phòng không hợp lệ.")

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
        masked_texts = [m for m, _ in masked_items]
        client, should_close = self._client_ctx()
        try:
            try:
                translated_list = self._translate_batch_clients5(
                    client, masked_texts, context.source_lang, context.target_lang
                )
            except Exception:
                translated_list = [
                    self._translate_one_fallback(client, m, context.source_lang, context.target_lang)
                    for m in masked_texts
                ]
            return [
                self._unmask_glossary(t.strip(), placeholders)
                for t, (_, placeholders) in zip(translated_list, masked_items)
            ]
        finally:
            if should_close:
                client.close()
