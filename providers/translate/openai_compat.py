from __future__ import annotations

import hashlib
import json
import logging
import random
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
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
)

logger = logging.getLogger("demo98.openai_api")

# 8 trạng thái chuẩn kiểm tra API Key (§08)
KEY_STATUS_CONNECTED = "CONNECTED"          # ĐÃ KẾT NỐI
KEY_STATUS_INVALID = "INVALID"              # KHÔNG HỢP LỆ
KEY_STATUS_NO_PERMISSION = "NO_PERMISSION"  # KHÔNG CÓ QUYỀN
KEY_STATUS_NO_CREDITS = "NO_CREDITS"        # HẾT CREDIT
KEY_STATUS_SPEND_LIMIT = "SPEND_LIMIT"      # ĐẠT GIỚI HẠN CHI TIÊU
KEY_STATUS_RATE_LIMITED = "RATE_LIMITED"    # QUÁ TẢI
KEY_STATUS_OFFLINE = "OFFLINE"              # MẤT KẾT NỐI
KEY_STATUS_UNVERIFIED = "UNVERIFIED"        # CHƯA XÁC MINH

KEY_STATUS_LABELS_VI: dict[str, str] = {
    KEY_STATUS_CONNECTED: "ĐÃ KẾT NỐI",
    KEY_STATUS_INVALID: "KHÔNG HỢP LỆ",
    KEY_STATUS_NO_PERMISSION: "KHÔNG CÓ QUYỀN",
    KEY_STATUS_NO_CREDITS: "HẾT CREDIT",
    KEY_STATUS_SPEND_LIMIT: "ĐẠT GIỚI HẠN CHI TIÊU",
    KEY_STATUS_RATE_LIMITED: "QUÁ TẢI",
    KEY_STATUS_OFFLINE: "MẤT KẾT NỐI",
    KEY_STATUS_UNVERIFIED: "CHƯA XÁC MINH",
}

_QUOTA_KEYWORDS = (
    "insufficient_quota",
    "you have no credits remaining",
    "no credits remaining",
    "credit balance exhausted",
    "credit balance is too low",
    "billing_hard_limit",
    "hard limit",
    "spend limit",
    "spending limit",
    "billing",
    "add credits",
    "exceeded your current quota",
    "quota exceeded",
)

_SPEND_LIMIT_KEYWORDS = (
    "billing_hard_limit",
    "hard limit",
    "spend limit",
    "spending limit",
    "monthly budget",
    "organization limit",
    "project limit",
)

_RATE_LIMIT_KEYWORDS = (
    "rate_limit_exceeded",
    "rate limit reached",
    "requests per min",
    "tokens per min",
    "rpm",
    "tpm",
    "too many requests",
    "please try again in",
)


def mask_api_key(api_key: str) -> str:
    """Che kín API key để ghi log/chẩn đoán an toàn (KHÔNG bao giờ lộ key đầy đủ · §01)."""
    k = (api_key or "").strip()
    if not k:
        return "(trống)"
    if len(k) <= 10:
        return f"{k[:2]}****{k[-2:]}" if len(k) >= 4 else "****"
    return f"{k[:7]}****{k[-4:]}"


def _key_fingerprint(api_key: str) -> str:
    return hashlib.sha256((api_key or "").strip().encode("utf-8", errors="ignore")).hexdigest()[:16]


@dataclass
class APIKeyHealthReport:
    """Báo cáo trạng thái xác thực API Key chuẩn 8 trạng thái (§08 — không bao giờ bịa số dư)."""

    status_code: str = KEY_STATUS_UNVERIFIED
    status_label_vi: str = "CHƯA XÁC MINH"
    ok: bool = False
    masked_key: str = "(trống)"
    provider_name: str = "OpenAI API"
    model_checked: str = ""
    model_accessible: bool | None = None
    available_models_count: int = 0
    credit_verified: bool = False  # Không kết luận còn credit chỉ vì GET /v1/models thành công!
    latency_ms: float = 0.0
    message_vi: str = ""
    technical_detail: str = ""


class OpenAIAPIError(RuntimeError):
    """Lỗi có phân loại chuẩn 3 nhánh HTTP 429 & đầy đủ metadata chẩn đoán đã che bí mật (§01 & §02)."""

    def __init__(
        self,
        message: str,
        *,
        http_status: int = 0,
        retryable: bool = False,
        retry_after_sec: float = 0.0,
        error_type: str = "",
        error_code: str = "",
        error_message: str = "",
        request_id: str = "",
        rate_kind: str = "",  # quota_exhausted | rate_limit | unknown_429 | invalid_key | permission_denied | model_not_found | server_error | network
        provider_id: str = "openai",
        provider_name: str = "OpenAI API",
        model_id: str = "",
        endpoint: str = "",
        masked_key: str = "",
        stage: str = "",
        cue_id: str = "",
        requests_sent: int = 0,
        retry_count: int = 0,
        timestamp: str = "",
    ) -> None:
        super().__init__(message)
        self.http_status = int(http_status)
        self.retryable = bool(retryable)
        self.retry_after_sec = max(0.0, float(retry_after_sec or 0.0))
        self.error_type = str(error_type or "")
        self.error_code = str(error_code or "")
        self.error_message = str(error_message or "")
        self.request_id = str(request_id or "")
        self.rate_kind = str(rate_kind or "")
        self.provider_id = str(provider_id or "openai")
        self.provider_name = str(provider_name or "OpenAI API")
        self.model_id = str(model_id or "")
        self.endpoint = str(endpoint or "")
        self.masked_key = str(masked_key or "")
        self.stage = str(stage or "")
        self.cue_id = str(cue_id or "")
        self.requests_sent = int(requests_sent)
        self.retry_count = int(retry_count)
        self.timestamp = timestamp or time.strftime("%Y-%m-%d %H:%M:%S")

    @property
    def is_quota_exhausted(self) -> bool:
        return self.rate_kind == "quota_exhausted"

    @property
    def is_rate_limit(self) -> bool:
        return self.rate_kind == "rate_limit"

    @property
    def is_unknown_429(self) -> bool:
        return self.rate_kind == "unknown_429"

    def user_summary_vi(self) -> str:
        if self.is_quota_exhausted:
            return (
                "Tài khoản OpenAI API hiện không còn đủ credit hoặc đã đạt giới hạn chi tiêu.\n"
                "Toàn bộ kết quả đã xử lý được giữ nguyên.\n"
                "Vui lòng kiểm tra thanh toán hoặc chọn nhà cung cấp dịch thuật khác."
            )
        if self.is_rate_limit:
            wait_txt = f" (chờ ~{int(round(self.retry_after_sec))} giây)" if self.retry_after_sec > 0 else ""
            return (
                f"OpenAI API đang tạm giới hạn tốc độ gửi yêu cầu (Rate Limit){wait_txt}.\n"
                "Kết quả đã dịch được giữ nguyên. Bạn có thể chờ giây lát rồi bấm Tiếp tục."
            )
        if self.is_unknown_429:
            return (
                "OpenAI API trả về mã HTTP 429 chưa xác định rõ nguyên nhân.\n"
                "Hệ thống đã tạm dừng gửi thêm yêu cầu để bảo toàn dữ liệu hiện có."
            )
        if self.rate_kind == "invalid_key":
            return "API Key không hợp lệ hoặc đã bị thu hồi. Vui lòng thay API Key mới rồi bấm Tiếp tục."
        if self.rate_kind == "permission_denied":
            return f"API Key hiện tại không có quyền sử dụng model '{self.model_id}'. Vui lòng kiểm tra quyền dự án hoặc đổi model."
        if self.rate_kind == "network":
            return "Không thể kết nối máy chủ OpenAI API (mất mạng hoặc quá thời gian chờ). Kết quả đã dịch được giữ nguyên."
        return str(self)

    def to_diagnostic_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "provider_name": self.provider_name,
            "model_id": self.model_id,
            "endpoint": self.endpoint,
            "masked_key": self.masked_key,
            "http_status": self.http_status,
            "rate_kind": self.rate_kind,
            "error_type": self.error_type,
            "error_code": self.error_code,
            "error_message": self.error_message,
            "request_id": self.request_id,
            "retry_after_sec": self.retry_after_sec,
            "retryable": self.retryable,
            "stage": self.stage,
            "cue_id": self.cue_id,
            "requests_sent": self.requests_sent,
            "retry_count": self.retry_count,
            "timestamp": self.timestamp,
        }


def classify_openai_http_error(
    *,
    http_status: int,
    error_type: str,
    error_code: str,
    error_message: str,
    retry_after_sec: float = 0.0,
) -> tuple[str, bool]:
    """Phân loại chính xác lỗi HTTP OpenAI thành (rate_kind, retryable) theo đúng 3 nhánh 429 (§02)."""
    combined = f"{error_type} {error_code} {error_message}".lower()

    if http_status == 401:
        return "invalid_key", False
    if http_status == 403:
        return "permission_denied", False
    if http_status == 404:
        return "model_not_found", False
    if http_status == 429:
        # Trường hợp A — Hết credit / Hạn mức chi tiêu (TUYỆT ĐỐI KHÔNG RETRY)
        if any(k in combined for k in _QUOTA_KEYWORDS):
            return "quota_exhausted", False
        # Trường hợp B — Rate Limit RPM/TPM (cho phép retry có backoff + jitter + tôn trọng Retry-After)
        if retry_after_sec > 0 or any(k in combined for k in _RATE_LIMIT_KEYWORDS):
            return "rate_limit", True
        # Trường hợp C — HTTP 429 không xác định rõ (dừng an toàn, không spam batch)
        return "unknown_429", False
    if http_status in (500, 502, 503, 504):
        return "server_error", True
    return "api_error", False


class OpenAICompatibleTranslateProvider(TranslateProvider):
    """Lớp nền dùng chung cho các API chuẩn OpenAI (/models và /chat/completions).

    Hỗ trợ Structured Outputs (json_schema strict=True), kiểm tra tương thích tham số từng model,
    Connection Pooling Keep-Alive, phân loại chính xác 3 nhánh HTTP 429 và cầu dao ngắt mạch khi hết credit.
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

        # Cầu dao ngắt mạch khi hết credit (theo dấu vân tay API Key — đổi key tự mở lại · §02/§09)
        self._breaker_lock = threading.Lock()
        self._exhausted_key_fp: str = ""
        self._exhausted_error: OpenAIAPIError | None = None
        self.requests_sent_count: int = 0
        self.requests_blocked_by_breaker: int = 0
        self.last_error: OpenAIAPIError | None = None

    def close(self) -> None:
        with self._pool_lock:
            if self._pooled_client is not None:
                try:
                    self._pooled_client.close()
                except Exception:
                    pass
                self._pooled_client = None

    def reset_quota_circuit_breaker(self) -> None:
        """Đặt lại cầu dao hạn mức khi người dùng đã nạp credit hoặc bấm Tiếp tục."""
        with self._breaker_lock:
            self._exhausted_key_fp = ""
            self._exhausted_error = None

    def is_quota_exhausted_for_current_key(self) -> bool:
        fp = _key_fingerprint(self._get_api_key())
        with self._breaker_lock:
            return bool(self._exhausted_key_fp and self._exhausted_key_fp == fp and self._exhausted_error is not None)

    def _trip_quota_breaker(self, api_key: str, err: OpenAIAPIError) -> None:
        fp = _key_fingerprint(api_key)
        with self._breaker_lock:
            self._exhausted_key_fp = fp
            self._exhausted_error = err

    def _check_quota_breaker(self, api_key: str, *, stage: str = "", cue_id: str = "") -> None:
        fp = _key_fingerprint(api_key)
        with self._breaker_lock:
            if self._exhausted_key_fp and self._exhausted_key_fp == fp and self._exhausted_error is not None:
                self.requests_blocked_by_breaker += 1
                prev = self._exhausted_error
                raise OpenAIAPIError(
                    str(prev),
                    http_status=prev.http_status or 429,
                    retryable=False,
                    error_type=prev.error_type or "insufficient_quota",
                    error_code=prev.error_code or "insufficient_quota",
                    error_message=prev.error_message,
                    request_id=prev.request_id,
                    rate_kind="quota_exhausted",
                    provider_id=self.provider_id,
                    provider_name=self.spec.name,
                    model_id=prev.model_id,
                    endpoint=prev.endpoint,
                    masked_key=mask_api_key(api_key),
                    stage=stage or prev.stage,
                    cue_id=cue_id or prev.cue_id,
                    requests_sent=self.requests_sent_count,
                )

    @property
    def base_url(self) -> str:
        raw = str(self.spec.default_options.get("base_url") or self.BASE_URL)
        return raw.rstrip("/")

    def _get_api_key(self) -> str:
        key = self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None
        return (key or "").strip()

    def _extra_headers(self) -> dict[str, str]:
        h: dict[str, str] = {}
        if self.config is not None and self.provider_id == "openai":
            org = str(self.config.get("openai_organization", "") or "").strip()
            proj = str(self.config.get("openai_project", "") or "").strip()
            if org:
                h["OpenAI-Organization"] = org
            if proj:
                h["OpenAI-Project"] = proj
        return h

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

    def check_api_key_health(self, model_id: str = "") -> APIKeyHealthReport:
        """Kiểm tra trạng thái API Key chính xác theo 8 trạng thái chuẩn (§08).
        KHÔNG gửi request tính phí tự ý và KHÔNG khẳng định còn credit chỉ vì GET /v1/models trả 200."""
        api_key = self._get_api_key()
        masked = mask_api_key(api_key)
        if not api_key:
            return APIKeyHealthReport(
                status_code=KEY_STATUS_UNVERIFIED,
                status_label_vi=KEY_STATUS_LABELS_VI[KEY_STATUS_UNVERIFIED],
                ok=False,
                masked_key=masked,
                provider_name=self.spec.name,
                model_checked=model_id,
                message_vi=f"Chưa nhập API Key cho {self.spec.name}.",
            )

        # Nếu key hiện tại vừa bị OpenAI báo hết credit / đạt giới hạn chi tiêu trong phiên -> phản ánh đúng thực tế!
        if self.is_quota_exhausted_for_current_key():
            prev = self._exhausted_error
            low = f"{prev.error_code} {prev.error_message}".lower() if prev else ""
            is_limit = any(k in low for k in _SPEND_LIMIT_KEYWORDS)
            st_code = KEY_STATUS_SPEND_LIMIT if is_limit else KEY_STATUS_NO_CREDITS
            return APIKeyHealthReport(
                status_code=st_code,
                status_label_vi=KEY_STATUS_LABELS_VI[st_code],
                ok=False,
                masked_key=masked,
                provider_name=self.spec.name,
                model_checked=model_id or (prev.model_id if prev else ""),
                credit_verified=True,
                message_vi=prev.user_summary_vi() if prev else "Tài khoản không đủ hạn mức.",
                technical_detail=json.dumps(prev.to_diagnostic_dict(), ensure_ascii=False) if prev else "",
            )

        t0 = time.perf_counter()
        try:
            models = self.list_models()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            ids = {m.id for m in models}
            req_m = (model_id or "").strip()
            if req_m and ids and req_m not in ids:
                return APIKeyHealthReport(
                    status_code=KEY_STATUS_NO_PERMISSION,
                    status_label_vi=KEY_STATUS_LABELS_VI[KEY_STATUS_NO_PERMISSION],
                    ok=False,
                    masked_key=masked,
                    provider_name=self.spec.name,
                    model_checked=req_m,
                    model_accessible=False,
                    available_models_count=len(models),
                    credit_verified=False,
                    latency_ms=latency,
                    message_vi=f"API Key hợp lệ nhưng không có quyền truy cập model '{req_m}' ({len(models)} model khác khả dụng).",
                )
            return APIKeyHealthReport(
                status_code=KEY_STATUS_CONNECTED,
                status_label_vi=KEY_STATUS_LABELS_VI[KEY_STATUS_CONNECTED],
                ok=True,
                masked_key=masked,
                provider_name=self.spec.name,
                model_checked=req_m,
                model_accessible=(True if req_m else None),
                available_models_count=len(models),
                credit_verified=False,
                latency_ms=latency,
                message_vi=(
                    f"Xác thực API Key {masked} thành công ({len(models)} model khả dụng, {latency} ms). "
                    "Lưu ý: kiểm tra danh sách model không xác nhận số dư credit cho tới khi chạy tác vụ thực tế."
                ),
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            err_msg = ""
            try:
                j = exc.response.json()
                err_msg = str((j.get("error") or {}).get("message") or "")
            except Exception:
                err_msg = (exc.response.text or "")[:180]
            if code == 401:
                st_code = KEY_STATUS_INVALID
                msg = f"API Key {masked} không hợp lệ hoặc đã bị thu hồi (HTTP 401)."
            elif code == 403:
                st_code = KEY_STATUS_NO_PERMISSION
                msg = f"API Key {masked} không có quyền truy cập tài nguyên (HTTP 403)."
            elif code == 429:
                rk, _ = classify_openai_http_error(http_status=429, error_type="", error_code="", error_message=err_msg)
                st_code = KEY_STATUS_NO_CREDITS if rk == "quota_exhausted" else KEY_STATUS_RATE_LIMITED
                msg = err_msg or "Dịch vụ trả lỗi HTTP 429."
            else:
                st_code = KEY_STATUS_UNVERIFIED
                msg = f"{self.spec.name} trả mã lỗi HTTP {code}: {err_msg}"
            return APIKeyHealthReport(
                status_code=st_code,
                status_label_vi=KEY_STATUS_LABELS_VI[st_code],
                ok=False,
                masked_key=masked,
                provider_name=self.spec.name,
                model_checked=model_id,
                message_vi=msg,
                technical_detail=f"HTTP {code}: {err_msg}",
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.NetworkError) as exc:
            return APIKeyHealthReport(
                status_code=KEY_STATUS_OFFLINE,
                status_label_vi=KEY_STATUS_LABELS_VI[KEY_STATUS_OFFLINE],
                ok=False,
                masked_key=masked,
                provider_name=self.spec.name,
                model_checked=model_id,
                message_vi=f"Không thể kết nối tới máy chủ {self.spec.name} (mất mạng hoặc quá thời gian chờ).",
                technical_detail=str(exc),
            )
        except Exception as exc:
            return APIKeyHealthReport(
                status_code=KEY_STATUS_UNVERIFIED,
                status_label_vi=KEY_STATUS_LABELS_VI[KEY_STATUS_UNVERIFIED],
                ok=False,
                masked_key=masked,
                provider_name=self.spec.name,
                model_checked=model_id,
                message_vi=f"Chưa xác minh được trạng thái {self.spec.name}: {exc}",
                technical_detail=str(exc),
            )

    def check_connection(self) -> ConnectionCheckResult:
        rep = self.check_api_key_health()
        status_map = {
            KEY_STATUS_CONNECTED: ConnectionStatus.CONNECTED,
            KEY_STATUS_INVALID: ConnectionStatus.EXPIRED,
            KEY_STATUS_NO_PERMISSION: ConnectionStatus.EXPIRED,
            KEY_STATUS_NO_CREDITS: ConnectionStatus.ERROR,
            KEY_STATUS_SPEND_LIMIT: ConnectionStatus.ERROR,
            KEY_STATUS_RATE_LIMITED: ConnectionStatus.ERROR,
            KEY_STATUS_OFFLINE: ConnectionStatus.DISCONNECTED,
            KEY_STATUS_UNVERIFIED: ConnectionStatus.DISCONNECTED if rep.masked_key == "(trống)" else ConnectionStatus.ERROR,
        }
        return ConnectionCheckResult(
            ok=rep.ok,
            status=status_map.get(rep.status_code, ConnectionStatus.ERROR),
            message=rep.message_vi,
            latency_ms=rep.latency_ms,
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
        stage: str = "translate",
        cue_id: str = "",
    ) -> dict[str, Any]:
        """Gọi OpenAI Chat Completions chuẩn Structured Outputs có cầu dao hết credit & phân loại 3 nhánh HTTP 429."""
        from core.openai_translation_engine import _extract_json_dict, model_capabilities_for

        api_key = self._get_api_key()
        masked = mask_api_key(api_key)
        endpoint = f"{self.base_url}/chat/completions"
        if not api_key:
            raise OpenAIAPIError(
                f"Chưa cấu hình API key cho {self.spec.name}.",
                http_status=401,
                retryable=False,
                rate_kind="invalid_key",
                provider_id=self.provider_id,
                provider_name=self.spec.name,
                model_id=model_id,
                endpoint=endpoint,
                masked_key=masked,
                stage=stage,
                cue_id=cue_id,
            )

        # Kiểm tra cầu dao hạn mức TRƯỚC khi gửi request (KHÔNG gửi thêm request chắc chắn fail · §02/§09)
        self._check_quota_breaker(api_key, stage=stage, cue_id=cue_id)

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
        self.requests_sent_count += 1
        try:
            try:
                resp = client.post(
                    endpoint,
                    headers=self._headers(api_key),
                    json=body,
                )
            except (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.NetworkError) as net_exc:
                err = OpenAIAPIError(
                    f"Mất kết nối hoặc quá thời gian chờ tới {self.spec.name} ({use_model}): {net_exc}",
                    http_status=0,
                    retryable=True,
                    rate_kind="network",
                    error_type=type(net_exc).__name__,
                    error_message=str(net_exc),
                    provider_id=self.provider_id,
                    provider_name=self.spec.name,
                    model_id=use_model,
                    endpoint=endpoint,
                    masked_key=masked,
                    stage=stage,
                    cue_id=cue_id,
                    requests_sent=self.requests_sent_count,
                )
                self.last_error = err
                raise err from net_exc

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
                req_id = str(resp.headers.get("x-request-id") or resp.headers.get("request-id") or "")
                err_type = ""
                err_code = ""
                err_detail = ""
                try:
                    jerr = resp.json()
                    if isinstance(jerr, dict) and isinstance(jerr.get("error"), dict):
                        eo = jerr["error"]
                        err_type = str(eo.get("type") or "")
                        err_code = str(eo.get("code") or "")
                        err_detail = str(eo.get("message") or "")
                except Exception:
                    err_detail = (resp.text or "")[:240]

                rate_kind, is_retry = classify_openai_http_error(
                    http_status=code,
                    error_type=err_type,
                    error_code=err_code,
                    error_message=err_detail,
                    retry_after_sec=retry_after,
                )
                api_err = OpenAIAPIError(
                    f"{self.spec.name} ({use_model}) trả lỗi HTTP {code}: {err_detail or resp.reason_phrase}",
                    http_status=code,
                    retryable=is_retry,
                    retry_after_sec=retry_after,
                    error_type=err_type,
                    error_code=err_code,
                    error_message=err_detail or str(resp.reason_phrase or ""),
                    request_id=req_id,
                    rate_kind=rate_kind,
                    provider_id=self.provider_id,
                    provider_name=self.spec.name,
                    model_id=use_model,
                    endpoint=endpoint,
                    masked_key=masked,
                    stage=stage,
                    cue_id=cue_id,
                    requests_sent=self.requests_sent_count,
                )
                self.last_error = api_err
                logger.warning(
                    "OpenAI API error [%s] key=%s model=%s stage=%s req_id=%s http=%d code=%s msg=%s",
                    rate_kind,
                    masked,
                    use_model,
                    stage,
                    req_id,
                    code,
                    err_code,
                    (err_detail or "")[:180],
                )
                if rate_kind == "quota_exhausted":
                    self._trip_quota_breaker(api_key, api_err)
                raise api_err
            data = resp.json()
        finally:
            if should_close:
                client.close()

        choices = data.get("choices", [])
        if not choices:
            raise OpenAIAPIError(
                f"{self.spec.name} ({use_model}) không trả về nội dung.",
                retryable=True,
                provider_id=self.provider_id,
                provider_name=self.spec.name,
                model_id=use_model,
                endpoint=endpoint,
                masked_key=masked,
                stage=stage,
                cue_id=cue_id,
                requests_sent=self.requests_sent_count,
            )
        msg = choices[0].get("message") or {}
        if msg.get("refusal"):
            raise OpenAIAPIError(
                f"{self.spec.name} ({use_model}) từ chối yêu cầu: {msg['refusal']}",
                retryable=False,
                provider_id=self.provider_id,
                provider_name=self.spec.name,
                model_id=use_model,
                endpoint=endpoint,
                masked_key=masked,
                stage=stage,
                cue_id=cue_id,
                requests_sent=self.requests_sent_count,
            )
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
                stage="translate",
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
            stage="translate",
        )
        trs, dubs = parse_translations_by_id(json.dumps(data, ensure_ascii=False), segments)
        for seg, dub in zip(segments, dubs):
            if dub and not seg.manual_edited:
                seg.dubbing_text = dub
        return trs
