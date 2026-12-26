from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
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
from providers.translate.prompt_utils import (
    build_translation_system_prompt,
    build_translation_user_prompt,
    parse_translations_by_id,
    parse_translations_json,
)


class OpenAIAPIError(RuntimeError):
    """Lỗi có phân loại HTTP status rõ ràng từ OpenAI / OpenAI-compatible API."""

    def __init__(self, message: str, *, http_status: int = 0, retryable: bool = False, retry_after_sec: float = 0.0) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.retryable = retryable
        self.retry_after_sec = retry_after_sec


class OpenAICompatibleTranslateProvider(TranslateProvider):
    """Lớp nền dùng chung cho các API chuẩn OpenAI (/models và /chat/completions).

    Hỗ trợ Structured Outputs (json_schema strict=True), kiểm tra tương thích tham số từng model
    (gpt-4.1 / gpt-4o / gpt-5 / o3 / o4), Vision multimodal, và đối chiếu tuyệt đối theo ID.
    """

    BASE_URL: str = "https://api.openai.com/v1"
    SUPPORTS_JSON_OBJECT_MODE: bool = True
    SUPPORTS_STRUCTURED_OUTPUTS: bool = False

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
        self._pooled_client: httpx.Client | None = None
        self._pool_lock = threading.Lock()
        self._resp_cache_lock = threading.Lock()
        self._resp_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._resp_cache_max = 128

    def close(self) -> None:
        with self._pool_lock:
            if self._pooled_client is not None:
                try:
                    self._pooled_client.close()
                except Exception:
                    pass
                self._pooled_client = None

    @property
    def base_url(self) -> str:
        raw = str(self.spec.default_options.get("base_url") or self.BASE_URL)
        return raw.rstrip("/")

    def _get_api_key(self) -> str:
        key = self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None
        return (key or "").strip()

    def _extra_headers(self) -> dict[str, str]:
        return {}

    def _headers(self, api_key: str) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        h.update(self._extra_headers())
        return h

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        """Tái sử dụng kết nối HTTP Keep-Alive (Connection Pooling + Timeout tách biệt connect/read · §15)."""
        if self._client is not None:
            return self._client, False
        with self._pool_lock:
            if self._pooled_client is None or self._pooled_client.is_closed:
                self._pooled_client = httpx.Client(
                    timeout=httpx.Timeout(connect=10.0, read=75.0, write=15.0, pool=10.0),
                    limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=45.0),
                )
            return self._pooled_client, False

    def _filter_model_id(self, model_id: str) -> bool:
        return bool(model_id)

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message=f"Chưa nhập API key cho {self.spec.name}. Vui lòng bấm 'Nhập API key' trong mục Kết nối.",
            )
        t0 = time.perf_counter()
        try:
            models = self.list_models()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối {self.spec.name} thành công ({len(models)} model khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            status = ConnectionStatus.EXPIRED if code in (401, 403) else ConnectionStatus.ERROR
            return ConnectionCheckResult(
                ok=False,
                status=status,
                message=f"{self.spec.name} trả mã lỗi HTTP {code}. Vui lòng kiểm tra lại API key.",
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối {self.spec.name}: {exc}",
            )

    def list_models(self) -> list[ModelInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        client, should_close = self._client_ctx()
        try:
            resp = client.get(f"{self.base_url}/models", headers=self._headers(api_key))
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        raw_list = data.get("data", []) if isinstance(data, dict) else []
        models: list[ModelInfo] = []
        for item in raw_list:
            mid = str(item.get("id", "")).strip()
            if not self._filter_model_id(mid):
                continue
            name = str(item.get("name") or mid)
            desc = str(item.get("description") or "")
            models.append(ModelInfo(id=mid, name=name if name == mid else f"{name} ({mid})", description=desc))
        models.sort(key=lambda m: m.id)
        return models

    def _resolve_model_id(self, requested: str = "") -> str:
        model_id = (requested or "").strip()
        if model_id:
            return model_id
        if self.config is not None and self.provider_id == "openai":
            cfg_m = str(self.config.get("openai_translation_model", "") or "").strip()
            if cfg_m:
                return cfg_m
        avail = self.list_models()
        if not avail:
            raise OpenAIAPIError(f"Không tìm thấy model khả dụng từ {self.spec.name}.", retryable=False)
        avail_ids = {m.id for m in avail}
        for pref in ("gpt-4.1", "gpt-5.4", "gpt-5.2", "gpt-4o", "gpt-4.1-mini", "gpt-4o-mini"):
            if pref in avail_ids:
                return pref
        return avail[0].id

    def call_structured_json(
        self,
        *,
        model_id: str,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
        temperature: float = 0.2,
        image_data_urls: list[str] | None = None,
    ) -> dict[str, Any]:
        """Gọi OpenAI Chat Completions chuẩn Structured Outputs (json_schema strict=True) có kiểm tra tương thích tham số."""
        from core.openai_translation_engine import _extract_json_dict, model_capabilities_for

        api_key = self._get_api_key()
        if not api_key:
            raise OpenAIAPIError(f"Chưa cấu hình API key cho {self.spec.name}.", http_status=401, retryable=False)
        use_model = self._resolve_model_id(model_id)
        caps = model_capabilities_for(use_model)

        if image_data_urls and caps["supports_vision"]:
            user_content: Any = [{"type": "text", "text": user_prompt}]
            for url in image_data_urls:
                user_content.append({"type": "image_url", "image_url": {"url": url, "detail": "low"}})
        else:
            user_content = user_prompt

        body: dict[str, Any] = {
            "model": use_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        if caps["supports_temperature"]:
            body["temperature"] = float(temperature)
        if json_schema is not None and self.SUPPORTS_STRUCTURED_OUTPUTS and caps["supports_structured_outputs"]:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": json_schema,
            }
        elif self.SUPPORTS_JSON_OBJECT_MODE:
            body["response_format"] = {"type": "json_object"}

        # Cache kết quả theo (model + system_prompt + user_prompt + schema) tránh gửi trùng yêu cầu trả phí (§11/§15)
        cache_key = ""
        if not image_data_urls:
            h_raw = f"{use_model}|{temperature:.2f}|{system_prompt}|{user_prompt}|{json.dumps(json_schema or {}, sort_keys=True)}"
            cache_key = hashlib.sha256(h_raw.encode("utf-8", errors="ignore")).hexdigest()
            with self._resp_cache_lock:
                cached_res = self._resp_cache.get(cache_key)
                if cached_res is not None:
                    self._resp_cache.move_to_end(cache_key)
                    return json.loads(json.dumps(cached_res))

        client, should_close = self._client_ctx()
        t_req0 = time.perf_counter()
        try:
            resp = client.post(
                f"{self.base_url}/chat/completions",
                headers=self._headers(api_key),
                json=body,
            )
            try:
                from core.perf_profiler import get_perf_profiler

                get_perf_profiler().record_api_latency((time.perf_counter() - t_req0) * 1000.0, stage="openai_api")
            except Exception:
                pass
            if resp.status_code >= 400:
                code = resp.status_code
                retry_after = 0.0
                try:
                    retry_after = float(resp.headers.get("retry-after", "0") or 0.0)
                except ValueError:
                    retry_after = 0.0
                err_detail = ""
                try:
                    jerr = resp.json()
                    if isinstance(jerr, dict) and isinstance(jerr.get("error"), dict):
                        err_detail = str(jerr["error"].get("message") or "")
                except Exception:
                    err_detail = (resp.text or "")[:240]
                low_err = err_detail.lower()
                is_quota_err = any(k in low_err for k in ("insufficient_quota", "no credits remaining", "add credits", "billing", "exceeded your current quota"))
                is_retry = code in (429, 500, 502, 503, 504) and (not is_quota_err)
                raise OpenAIAPIError(
                    f"{self.spec.name} ({use_model}) trả lỗi HTTP {code}: {err_detail or resp.reason_phrase}",
                    http_status=code,
                    retryable=is_retry,
                    retry_after_sec=retry_after,
                )
            data = resp.json()
        finally:
            if should_close:
                client.close()

        choices = data.get("choices", [])
        if not choices:
            raise OpenAIAPIError(f"{self.spec.name} ({use_model}) không trả về nội dung.", retryable=True)
        msg = choices[0].get("message") or {}
        if msg.get("refusal"):
            raise OpenAIAPIError(f"{self.spec.name} ({use_model}) từ chối yêu cầu: {msg['refusal']}", retryable=False)
        content = str(msg.get("content", ""))
        parsed = _extract_json_dict(content)
        if cache_key and isinstance(parsed, dict):
            with self._resp_cache_lock:
                self._resp_cache[cache_key] = json.loads(json.dumps(parsed))
                while len(self._resp_cache) > self._resp_cache_max:
                    self._resp_cache.popitem(last=False)
        return parsed

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        from core.openai_translation_engine import schema_translation_items

        model_id = self._resolve_model_id(context.model)
        sys_prompt = build_translation_system_prompt(context, glossary)
        user_prompt = build_translation_user_prompt(segments, context)

        if self.SUPPORTS_STRUCTURED_OUTPUTS:
            data = self.call_structured_json(
                model_id=model_id,
                system_prompt=sys_prompt,
                user_prompt=user_prompt,
                json_schema=schema_translation_items("dm_direct_translate"),
                temperature=0.2,
            )
            trs, dubs = parse_translations_by_id(json.dumps(data, ensure_ascii=False), segments)
            for seg, dub in zip(segments, dubs):
                if dub and not seg.manual_edited:
                    seg.dubbing_text = dub
            return trs

        data = self.call_structured_json(
            model_id=model_id,
            system_prompt=sys_prompt,
            user_prompt=user_prompt,
            json_schema=None,
            temperature=0.2,
        )
        trs, dubs = parse_translations_by_id(json.dumps(data, ensure_ascii=False), segments)
        for seg, dub in zip(segments, dubs):
            if dub and not seg.manual_edited:
                seg.dubbing_text = dub
        return trs
