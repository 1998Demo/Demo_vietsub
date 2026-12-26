from __future__ import annotations

import os
import time
from typing import Any

import httpx

from core.google_ai_manager import (
    GEMINI_API_BASE,
    GeminiPermissionError,
    GoogleAIManager,
    parse_google_http_error,
    redact_google_secrets,
)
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
    sanitize_subtitle_text,
)


class GeminiTranslateProvider(TranslateProvider):
    """Adapter Google Gemini API chính thức (REST v1beta).

    - Tự động giải quyết thứ tự ưu tiên API Key (Hồ sơ đang chọn -> Windows Credential Manager -> Biến môi trường).
    - Hỗ trợ phân trang GET /v1beta/models để nhận diện đầy đủ model được cấp quyền.
    - Phân tích chuyên sâu HTTP 403 (PERMISSION_DENIED, API_KEY_INVALID, SERVICE_DISABLED, BILLING_DISABLED...)
      và dừng ngay không retry vô ích để bảo toàn checkpoint dịch thuật.
    """

    BASE_URL = GEMINI_API_BASE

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

    def _get_api_key(self) -> str:
        # Ưu tiên lấy qua GoogleAIManager nếu có đủ config + secrets
        if self.config is not None and self.secrets is not None:
            mgr = GoogleAIManager(self.config, self.secrets, http_client=self._client)
            res = mgr.resolve_active_api_key()
            if res.active_key:
                return res.active_key
        key = self.secrets.get_secret(self.provider_id, field="api_key") if self.secrets else None
        if key and key.strip():
            return key.strip()
        return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=60.0), True

    def check_connection(self) -> ConnectionCheckResult:
        api_key = self._get_api_key()
        if not api_key:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.DISCONNECTED,
                message="Chưa cấu hình Gemini API Key. Vào Cài đặt → Tài khoản Google & Gemini AI để thêm khóa.",
            )
        t0 = time.perf_counter()
        try:
            models = self.list_models()
            latency = round((time.perf_counter() - t0) * 1000, 1)
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối Gemini API thành công ({len(models)} model khả dụng, {latency} ms).",
                latency_ms=latency,
            )
        except GeminiPermissionError as pe:
            d = pe.diagnosis
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.EXPIRED,
                message=f"{d.vi_title} ({d.reason}): {d.vi_explanation} → {d.vi_action}",
            )
        except httpx.HTTPStatusError as exc:
            diag = parse_google_http_error(exc.response.status_code, exc.response.text)
            status = ConnectionStatus.EXPIRED if exc.response.status_code in (401, 403) else ConnectionStatus.ERROR
            return ConnectionCheckResult(
                ok=False,
                status=status,
                message=f"{diag.vi_title}: {diag.vi_explanation}",
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không thể kết nối Gemini API: {redact_google_secrets(str(exc))}",
            )

    def list_models(self) -> list[ModelInfo]:
        api_key = self._get_api_key()
        if not api_key:
            return []
        client, should_close = self._client_ctx()
        raw_items: list[dict[str, Any]] = []
        page_token: str | None = None
        try:
            for _ in range(10):
                params: dict[str, Any] = {"pageSize": 100}
                if page_token:
                    params["pageToken"] = page_token
                resp = client.get(
                    f"{self.BASE_URL}/models",
                    headers={"x-goog-api-key": api_key},
                    params=params,
                )
                if resp.status_code >= 400:
                    diag = parse_google_http_error(resp.status_code, resp.text)
                    if resp.status_code in (401, 403):
                        raise GeminiPermissionError(diag)
                    resp.raise_for_status()
                data = resp.json()
                raw_items.extend(data.get("models", []))
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        finally:
            if should_close:
                client.close()

        models: list[ModelInfo] = []
        _blocked = ("tts", "imagen", "veo", "embedding", "aqa", "audio", "robotics", "computer-use")
        for item in raw_items:
            methods = item.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            raw_name = str(item.get("name", ""))
            model_id = raw_name.removeprefix("models/")
            low_id = model_id.lower()
            if any(b in low_id for b in _blocked):
                continue
            display_name = str(item.get("displayName") or model_id)
            desc = str(item.get("description") or "")
            models.append(ModelInfo(id=model_id, name=f"{display_name} ({model_id})", description=desc))
        # Ưu tiên model Gemini mới hoạt động ổn định (3.5-flash-lite / flash-lite-latest / 4-hydrogen / 3.8-flash)
        # Đặt gemini-2.5-flash xuống cuối vì Google đã ngừng cấp cho API key mới (HTTP 404).
        def _prio(m: ModelInfo) -> int:
            s = m.id.lower()
            if s == "gemini-3.5-flash-lite":
                return 0
            if s == "gemini-flash-lite-latest":
                return 1
            if s == "gemini-4-hydrogen":
                return 2
            if "3.8-flash" in s or "3.5-flash" in s:
                return 3
            if "flash-latest" in s or "3.1-flash" in s:
                return 4
            if s.startswith("gemini-4-") or s.startswith("gemini-3"):
                return 5
            if "2.5-flash" in s and "lite" not in s:
                return 6
            if "2.5-pro" in s:
                return 7
            if "2.0-flash" in s and "lite" not in s:
                return 8
            return 9
        models.sort(key=_prio)
        return models

    _FALLBACK_MODELS: tuple[str, ...] = (
        "gemini-3.5-flash-lite",
        "gemini-4-hydrogen",
        "gemini-flash-lite-latest",
        "gemini-3.8-flash",
        "gemini-flash-latest",
    )

    _ROTATABLE_STATUSES: tuple[int, ...] = (404, 429, 500, 502, 503, 504)

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        api_key = self._get_api_key()
        if not api_key:
            raise RuntimeError("Chưa cấu hình Gemini API Key.")
        model_id = context.model.strip().removeprefix("models/")
        if not model_id or model_id in ("AUTO", "gemini-web-active"):
            avail = self.list_models()
            if not avail:
                raise RuntimeError("Không tìm thấy model Gemini nào khả dụng từ API.")
            model_id = avail[0].id

        sys_prompt = build_translation_system_prompt(context, glossary)
        user_prompt = build_translation_user_prompt(segments, context)

        body = {
            "systemInstruction": {"parts": [{"text": sys_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {
                        "translations": {
                            "type": "ARRAY",
                            "items": {"type": "STRING"},
                        }
                    },
                    "required": ["translations"],
                },
            },
        }

        strict_manual = bool(getattr(context, "strict_model", False))
        client, should_close = self._client_ctx()
        last_exc: Exception | None = None
        last_resp: httpx.Response | None = None
        data: dict[str, Any] | None = None
        try:
            # Chế độ dịch thủ công: TUYỆT ĐỐI chỉ dùng đúng model người dùng đã chọn, không tự xoay model khác (§04)
            candidates_to_try = [model_id] if strict_manual else ([model_id] + [m for m in self._FALLBACK_MODELS if m != model_id])
            max_rounds = 1 if (strict_manual or self._client is not None) else 2
            for round_idx in range(max_rounds):
                for idx, target_model in enumerate(candidates_to_try):
                    try:
                        resp = client.post(
                            f"{self.BASE_URL}/models/{target_model}:generateContent",
                            headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                            json=body,
                        )
                    except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
                        last_exc = exc
                        if self._client is None and not strict_manual:
                            time.sleep(0.8)
                        continue

                    last_resp = resp
                    if resp.status_code in (401, 403):
                        diag = parse_google_http_error(resp.status_code, resp.text)
                        raise GeminiPermissionError(diag)
                    if resp.status_code in self._ROTATABLE_STATUSES:
                        has_more = (not strict_manual) and ((idx < len(candidates_to_try) - 1) or (round_idx < max_rounds - 1))
                        if has_more:
                            if self._client is None and resp.status_code != 404:
                                time.sleep(0.8 if round_idx == 0 else 1.8)
                            continue
                        break
                    if resp.status_code >= 400:
                        resp.raise_for_status()
                    data = resp.json()
                    break
                if data is not None:
                    break
        finally:
            if should_close:
                client.close()

        if data is None:
            # Chế độ thủ công KHÔNG BAO GIỜ tự chuyển sang nhà cung cấp khác (§04)
            if (not strict_manual) and self._client is None and (
                (last_resp is not None and last_resp.status_code in (429, 500, 502, 503, 504))
                or last_exc is not None
            ):
                try:
                    from providers.translate.google_translate import GoogleTranslateProvider

                    fallback_spec = ProviderSpec(
                        id="google_translate",
                        name="Google Translate (Dự phòng quá tải Gemini)",
                        kind="translate",
                        adapter="providers.translate.google_translate:GoogleTranslateProvider",
                    )
                    return GoogleTranslateProvider(fallback_spec).translate(segments, context, glossary)
                except Exception:
                    pass
            if last_resp is not None and last_resp.status_code >= 400:
                last_resp.raise_for_status()
            if last_exc is not None:
                raise last_exc
            raise RuntimeError("Không thể nhận phản hồi từ Gemini API.")

        candidates = data.get("candidates", [])
        if not candidates:
            raise RuntimeError("Gemini API không trả về nội dung dịch.")
        parts = candidates[0].get("content", {}).get("parts", [])
        raw_text = "".join(str(p.get("text", "")) for p in parts)
        try:
            trs, _dubs = parse_translations_by_id(raw_text, segments)
            if len(trs) == len(segments):
                return [sanitize_subtitle_text(t) for t in trs]
        except Exception:
            pass
        return [sanitize_subtitle_text(t) for t in parse_translations_json(raw_text)]
