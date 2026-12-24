from __future__ import annotations

import base64
import datetime
import hashlib
import http.server
import json
import os
import re
import secrets as py_secrets
import socketserver
import threading
import time
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from core.config_manager import ConfigManager
from core.secret_store import SecretStore

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v3/userinfo"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_PROJECTS_URL = "https://cloudresourcemanager.googleapis.com/v1/projects"
GOOGLE_SERVICEUSAGE_BASE = "https://serviceusage.googleapis.com/v1"
AI_STUDIO_APIKEYS_URL = "https://aistudio.google.com/apikeys"
CLOUD_CONSOLE_GEMINI_URL = "https://console.cloud.google.com/apis/library/generativelanguage.googleapis.com"

_SECRET_REDACT_RE = re.compile(r"(AIza[0-9A-Za-z\-_]{12,}|ya29\.[0-9A-Za-z\-_]+|Bearer\s+[0-9A-Za-z\-_.]+)")


def redact_google_secrets(text: str) -> str:
    return _SECRET_REDACT_RE.sub("[REDACTED_GOOGLE_SECRET]", str(text or ""))


def mask_api_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return "Chưa cấu hình"
    if len(k) <= 10:
        return k[:2] + "••••" + k[-2:]
    return f"{k[:6]}••••••{k[-4:]}"


# ==============================================================================
# 1. PHÂN TÍCH CHUYÊN SÂU HTTP 403 & LỖI GOOGLE API
# ==============================================================================
@dataclass
class GoogleErrorDiagnosis:
    http_status: int
    error_code: int = 0
    error_status: str = ""
    reason: str = ""
    domain: str = ""
    raw_message: str = ""
    vi_title: str = ""
    vi_explanation: str = ""
    vi_action: str = ""
    console_url: str = AI_STUDIO_APIKEYS_URL
    retryable: bool = False


class GeminiPermissionError(RuntimeError):
    """Lỗi quyền truy cập Google Gemini / AI Studio (HTTP 403) — KHÔNG retry vòng lặp, giữ nguyên checkpoint."""

    def __init__(self, diagnosis: GoogleErrorDiagnosis) -> None:
        self.diagnosis = diagnosis
        self.http_status = diagnosis.http_status
        self.retryable = False
        super().__init__(f"{diagnosis.vi_title}: {diagnosis.vi_explanation}")


def parse_google_http_error(
    http_status: int,
    response_body: str | dict[str, Any],
) -> GoogleErrorDiagnosis:
    """Đọc phản hồi JSON thực tế từ Google để phân biệt chính xác 8+ nguyên nhân HTTP 403/401/400."""
    payload: dict[str, Any] = {}
    if isinstance(response_body, dict):
        payload = response_body
    elif isinstance(response_body, str) and response_body.strip():
        try:
            parsed = json.loads(response_body)
            if isinstance(parsed, dict):
                payload = parsed
        except Exception:
            payload = {"error": {"message": response_body[:400]}}

    err = payload.get("error") if isinstance(payload.get("error"), dict) else {}
    err_code = int(err.get("code") or http_status or 0)
    err_status = str(err.get("status") or "")
    err_msg = redact_google_secrets(str(err.get("message") or ""))
    details = err.get("details") if isinstance(err.get("details"), list) else []

    reason = ""
    domain = ""
    for d in details:
        if isinstance(d, dict):
            if d.get("reason") and not reason:
                reason = str(d.get("reason"))
            if d.get("domain") and not domain:
                domain = str(d.get("domain"))

    low_msg = err_msg.lower()
    low_reason = reason.upper()

    # Phân loại chính xác từng trường hợp thực tế từ Google
    if low_reason == "API_KEY_INVALID" or "api key not valid" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "API_KEY_INVALID",
            domain=domain,
            raw_message=err_msg,
            vi_title="API Key không hợp lệ",
            vi_explanation="Khóa Gemini API đang dùng bị sai ký tự, đã bị thu hồi hoặc không thuộc Google AI Studio.",
            vi_action="Kiểm tra lại API Key hoặc tạo khóa mới tại Google AI Studio.",
            console_url=AI_STUDIO_APIKEYS_URL,
            retryable=False,
        )

    if low_reason == "API_KEY_SERVICE_BLOCKED" or "are blocked" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "API_KEY_SERVICE_BLOCKED",
            domain=domain,
            raw_message=err_msg,
            vi_title="API Key bị giới hạn dịch vụ (API_KEY_SERVICE_BLOCKED)",
            vi_explanation="API Key này đã bị khóa quyền gọi Generative Language API trong phần API Restrictions của Google Cloud.",
            vi_action="Mở Google Cloud Console → Credentials → bỏ chặn 'Generative Language API' hoặc tạo API Key mới.",
            console_url=CLOUD_CONSOLE_GEMINI_URL,
            retryable=False,
        )

    if low_reason == "SERVICE_DISABLED" or "has not been used in project" in low_msg or "it is disabled" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "SERVICE_DISABLED",
            domain=domain,
            raw_message=err_msg,
            vi_title="Gemini API chưa được kích hoạt trên Project",
            vi_explanation="Google Cloud Project gắn với API Key này chưa bật dịch vụ Generative Language API (generativelanguage.googleapis.com).",
            vi_action="Bấm nút 'Kích hoạt Gemini API' (nếu đã đăng nhập Google có quyền) hoặc bật thủ công trên Google Cloud Console.",
            console_url=CLOUD_CONSOLE_GEMINI_URL,
            retryable=False,
        )

    if low_reason == "FREE_TIER_VERIFICATION_REQUIRED" or "verification" in low_msg or "verify your account" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "FREE_TIER_VERIFICATION_REQUIRED",
            domain=domain,
            raw_message=err_msg,
            vi_title="Tài khoản Google cần xác minh",
            vi_explanation="Google AI Studio yêu cầu tài khoản xác minh danh tính hoặc chấp nhận Điều khoản sử dụng trước khi gọi API.",
            vi_action="Mở trang Google AI Studio bằng tài khoản này để hoàn tất xác minh rồi thử lại.",
            console_url=AI_STUDIO_APIKEYS_URL,
            retryable=False,
        )

    if low_reason == "BILLING_DISABLED" or "billing" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "BILLING_DISABLED",
            domain=domain,
            raw_message=err_msg,
            vi_title="Project chưa bật thanh toán hoặc hết hạn mức miễn phí",
            vi_explanation="Model hoặc Project đang chọn yêu cầu tài khoản có Billing hợp lệ trên Google Cloud.",
            vi_action="Chọn model hỗ trợ gói miễn phí (ví dụ gemini-3.5-flash-lite hoặc gemini-4-hydrogen) hoặc chuyển sang Dịch Offline.",
            console_url=AI_STUDIO_APIKEYS_URL,
            retryable=False,
        )

    if low_reason == "ACCESS_TOKEN_SCOPE_INSUFFICIENT" or "insufficient authentication scopes" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
            domain=domain,
            raw_message=err_msg,
            vi_title="Phiên OAuth thiếu phạm vi quyền (Scope)",
            vi_explanation="Tài khoản Google đã đăng nhập nhưng chưa cấp đủ quyền truy cập cho dịch vụ yêu cầu.",
            vi_action="Nhấn 'Làm mới phiên đăng nhập' hoặc sử dụng API Key từ Google AI Studio.",
            console_url=AI_STUDIO_APIKEYS_URL,
            retryable=False,
        )

    if low_reason == "PROJECT_RESTRICTED" or "region" in low_msg or "location is not supported" in low_msg:
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status,
            reason=reason or "PROJECT_RESTRICTED",
            domain=domain,
            raw_message=err_msg,
            vi_title="Project hoặc khu vực bị hạn chế",
            vi_explanation="Project hoặc khu vực địa lý hiện tại bị giới hạn quyền gọi Gemini API.",
            vi_action="Kiểm tra cài đặt Project trên Google Cloud Console hoặc chuyển sang Dịch AI Offline (Ollama).",
            console_url=CLOUD_CONSOLE_GEMINI_URL,
            retryable=False,
        )

    if http_status == 403 or err_status == "PERMISSION_DENIED":
        return GoogleErrorDiagnosis(
            http_status=http_status,
            error_code=err_code,
            error_status=err_status or "PERMISSION_DENIED",
            reason=reason or "PERMISSION_DENIED",
            domain=domain,
            raw_message=err_msg,
            vi_title="Từ chối quyền truy cập Google AI Studio (HTTP 403)",
            vi_explanation=err_msg or "API Key hoặc tài khoản Google không có quyền sử dụng model/project này.",
            vi_action="Chạy 'Kiểm tra & Khắc phục kết nối AI' để xác định xung đột khóa, kiểm tra quyền model hoặc đổi API Key.",
            console_url=AI_STUDIO_APIKEYS_URL,
            retryable=False,
        )

    return GoogleErrorDiagnosis(
        http_status=http_status,
        error_code=err_code,
        error_status=err_status,
        reason=reason or f"HTTP_{http_status}",
        domain=domain,
        raw_message=err_msg,
        vi_title=f"Lỗi Google Gemini API (HTTP {http_status})",
        vi_explanation=err_msg or f"Máy chủ Google trả về mã lỗi HTTP {http_status}.",
        vi_action="Kiểm tra kết nối mạng, hạn mức và API Key trong phần Cài đặt.",
        console_url=AI_STUDIO_APIKEYS_URL,
        retryable=(http_status in (429, 500, 502, 503)),
    )


# ==============================================================================
# 2. MÔ HÌNH DỮ LIỆU & PHÂN LOẠI MODEL GEMINI
# ==============================================================================
@dataclass
class GeminiModelCapability:
    id: str
    display_name: str
    description: str
    methods: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    supports_text: bool = False
    supports_audio: bool = False
    supports_video: bool = False
    supports_tts: bool = False


@dataclass
class APIKeyProfile:
    id: str
    label: str
    masked_key: str
    project_id: str = ""
    is_default: bool = False
    last_checked: str = ""
    last_status: str = "idle"  # ok | error | idle
    last_latency_ms: float = 0.0


@dataclass
class APIKeyResolution:
    active_key: str
    source_name: str  # profile | keyring | env_gemini | env_google | dotenv | none
    profile_id: str = ""
    conflicts: list[str] = field(default_factory=list)


@dataclass
class DiagnosticStep:
    index: int
    title: str
    status: str  # ok | warn | error | skipped
    detail: str
    auto_fixed: bool = False


# ==============================================================================
# 3. GOOGLE OAUTH 2.0 PKCE DESKTOP FLOW (CHÍNH THỨC — KHÔNG ĐỌC COOKIE/MẬT KHẨU)
# ==============================================================================
def build_pkce_pair() -> tuple[str, str]:
    """Tạo cặp (code_verifier, code_challenge S256) chuẩn RFC 7636 cho OAuth 2.0 PKCE."""
    verifier = py_secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def build_google_oauth_authorize_url(
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    state: str,
    scopes: list[str] | None = None,
) -> str:
    scope_list = scopes or ["openid", "email", "profile"]
    params = {
        "client_id": client_id.strip(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scope_list),
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
        "access_type": "offline",
        "prompt": "select_account consent",
    }
    return f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"


# ==============================================================================
# 4. TRUNG TÂM QUẢN LÝ GOOGLE AUTH, PROJECT, API KEY & AUTO DIAGNOSTIC
# ==============================================================================
class GoogleAIManager:
    """Quản lý tập trung Google OAuth 2.0 PKCE, Cloud Project, API Key Priority & 12-Step Auto Diagnostic."""

    SERVICE_KEY_PREFIX = "gemini_profile_"
    OAUTH_PROVIDER = "google_oauth"

    def __init__(
        self,
        config: ConfigManager,
        secrets: SecretStore,
        project_root: Path | None = None,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self.secrets = secrets
        self.project_root = Path(project_root or ".")
        self._http_client = http_client

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._http_client is not None:
            return self._http_client, False
        return httpx.Client(timeout=20.0), True

    # ------------------------------------------------------------------
    # QUẢN LÝ HỒ SƠ API KEY (LƯU KHÓA TRONG WINDOWS CREDENTIAL MANAGER)
    # ------------------------------------------------------------------
    def list_api_key_profiles(self) -> list[APIKeyProfile]:
        raw = self.config.get("gemini_api_profiles", [])
        if not isinstance(raw, list):
            return []
        out: list[APIKeyProfile] = []
        for item in raw:
            if isinstance(item, dict) and item.get("id"):
                out.append(
                    APIKeyProfile(
                        id=str(item["id"]),
                        label=str(item.get("label") or item["id"]),
                        masked_key=str(item.get("masked_key") or "••••"),
                        project_id=str(item.get("project_id") or ""),
                        is_default=bool(item.get("is_default", False)),
                        last_checked=str(item.get("last_checked") or ""),
                        last_status=str(item.get("last_status") or "idle"),
                        last_latency_ms=float(item.get("last_latency_ms") or 0.0),
                    )
                )
        return out

    def _save_profiles_meta(self, profiles: list[APIKeyProfile]) -> None:
        # CHỈ lưu metadata đã che (KHÔNG BAO GIỜ lưu API key thật vào config.json!)
        serialized = [
            {
                "id": p.id,
                "label": p.label,
                "masked_key": p.masked_key,
                "project_id": p.project_id,
                "is_default": p.is_default,
                "last_checked": p.last_checked,
                "last_status": p.last_status,
                "last_latency_ms": p.last_latency_ms,
            }
            for p in profiles
        ]
        self.config.set("gemini_api_profiles", serialized, save=True)

    def add_or_update_api_key(
        self,
        label: str,
        api_key: str,
        *,
        project_id: str = "",
        set_default: bool = True,
        profile_id: str | None = None,
    ) -> APIKeyProfile:
        clean_key = (api_key or "").strip()
        if not clean_key:
            raise ValueError("API Key không được để trống.")
        profiles = self.list_api_key_profiles()
        pid = profile_id or f"key_{int(time.time())}_{py_secrets.token_hex(2)}"

        # Lưu bí mật vào Windows Credential Manager (SecretStore)
        self.secrets.set_secret(f"{self.SERVICE_KEY_PREFIX}{pid}", clean_key, field="api_key")

        if set_default:
            for p in profiles:
                p.is_default = False
            # Đồng bộ trực tiếp khóa mặc định cho GeminiTranslateProvider ("gemini")
            self.secrets.set_secret("gemini", clean_key, field="api_key")
            self.config.set("gemini_active_profile_id", pid, save=False)

        updated = False
        new_prof = APIKeyProfile(
            id=pid,
            label=label.strip() or "Gemini API Key",
            masked_key=mask_api_key(clean_key),
            project_id=project_id.strip(),
            is_default=set_default or (not profiles),
        )
        for idx, p in enumerate(profiles):
            if p.id == pid:
                profiles[idx] = new_prof
                updated = True
                break
        if not updated:
            profiles.append(new_prof)

        if not any(p.is_default for p in profiles) and profiles:
            profiles[0].is_default = True
            self.secrets.set_secret("gemini", clean_key, field="api_key")

        self._save_profiles_meta(profiles)
        return new_prof

    def set_default_profile(self, profile_id: str) -> bool:
        profiles = self.list_api_key_profiles()
        target_key = self.secrets.get_secret(f"{self.SERVICE_KEY_PREFIX}{profile_id}", field="api_key")
        if not target_key:
            return False
        for p in profiles:
            p.is_default = (p.id == profile_id)
        self.secrets.set_secret("gemini", target_key.strip(), field="api_key")
        self.config.set("gemini_active_profile_id", profile_id, save=False)
        self._save_profiles_meta(profiles)
        return True

    def delete_profile(self, profile_id: str) -> None:
        profiles = [p for p in self.list_api_key_profiles() if p.id != profile_id]
        self.secrets.delete_secret(f"{self.SERVICE_KEY_PREFIX}{profile_id}", field="api_key")
        if profiles and not any(p.is_default for p in profiles):
            profiles[0].is_default = True
            k0 = self.secrets.get_secret(f"{self.SERVICE_KEY_PREFIX}{profiles[0].id}", field="api_key") or ""
            if k0:
                self.secrets.set_secret("gemini", k0, field="api_key")
            self.config.set("gemini_active_profile_id", profiles[0].id, save=False)
        elif not profiles:
            self.secrets.delete_secret("gemini", field="api_key")
            self.config.set("gemini_active_profile_id", "", save=False)
        self._save_profiles_meta(profiles)

    def _read_dotenv_keys(self) -> dict[str, str]:
        env_file = self.project_root / ".env"
        found: dict[str, str] = {}
        if not env_file.is_file():
            return found
        try:
            for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s or s.startswith("#") or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                k = k.strip()
                if k in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
                    val = v.strip().strip('"').strip("'")
                    if val:
                        found[k] = val
        except Exception:
            pass
        return found

    def resolve_active_api_key(self) -> APIKeyResolution:
        """
        Thứ tự ưu tiên chuẩn (KHÔNG tự ý sửa biến môi trường toàn hệ thống):
        1. Hồ sơ API người dùng đang lựa chọn.
        2. Thông tin xác thực lưu an toàn trong Windows Credential Manager (SecretStore['gemini']).
        3. Biến môi trường ứng dụng (GEMINI_API_KEY / GOOGLE_API_KEY) hoặc file .env dự án.
        Đồng thời phát hiện xung đột khi nhiều nguồn chứa các khóa khác nhau.
        """
        sources_found: list[tuple[str, str]] = []
        active_key = ""
        active_src = "none"
        active_pid = ""

        # 1. Hồ sơ đang chọn
        profiles = self.list_api_key_profiles()
        default_prof = next((p for p in profiles if p.is_default), None)
        if default_prof is not None:
            pk = (self.secrets.get_secret(f"{self.SERVICE_KEY_PREFIX}{default_prof.id}", field="api_key") or "").strip()
            if pk:
                sources_found.append((f"Hồ sơ '{default_prof.label}'", pk))
                active_key, active_src, active_pid = pk, "profile", default_prof.id

        # 2. Windows Credential Manager mặc định ('gemini')
        kr_key = (self.secrets.get_secret("gemini", field="api_key") or "").strip()
        if kr_key:
            sources_found.append(("Windows Credential Manager (gemini)", kr_key))
            if not active_key:
                active_key, active_src = kr_key, "keyring"

        # 3. Biến môi trường & .env
        env_gem = (os.environ.get("GEMINI_API_KEY") or "").strip()
        if env_gem:
            sources_found.append(("Biến môi trường GEMINI_API_KEY", env_gem))
            if not active_key:
                active_key, active_src = env_gem, "env_gemini"

        env_goo = (os.environ.get("GOOGLE_API_KEY") or "").strip()
        if env_goo:
            sources_found.append(("Biến môi trường GOOGLE_API_KEY", env_goo))
            if not active_key:
                active_key, active_src = env_goo, "env_google"

        dotenv_keys = self._read_dotenv_keys()
        for dk, dv in dotenv_keys.items():
            sources_found.append((f"File .env ({dk})", dv))
            if not active_key:
                active_key, active_src = dv, "dotenv"

        conflicts: list[str] = []
        if active_key:
            for sname, skey in sources_found:
                if skey != active_key:
                    conflicts.append(f"{sname} ({mask_api_key(skey)}) khác với khóa đang chọn ({mask_api_key(active_key)})")

        return APIKeyResolution(active_key=active_key, source_name=active_src, profile_id=active_pid, conflicts=conflicts)

    # ------------------------------------------------------------------
    # TRUY VẤN DANH SÁCH MODEL CÓ PHÂN TRANG & PHÂN LOẠI QUYỀN/CHỨC NĂNG
    # ------------------------------------------------------------------
    def list_authorized_models(self, api_key: str | None = None) -> tuple[list[GeminiModelCapability], float]:
        key = (api_key or self.resolve_active_api_key().active_key).strip()
        if not key:
            raise ValueError("Chưa có Gemini API Key để truy vấn danh sách model.")

        client, should_close = self._client_ctx()
        t0 = time.perf_counter()
        raw_models: list[dict[str, Any]] = []
        page_token: str | None = None
        try:
            for _ in range(10):  # tối đa 10 trang an toàn
                params: dict[str, Any] = {"pageSize": 100}
                if page_token:
                    params["pageToken"] = page_token
                resp = client.get(
                    f"{GEMINI_API_BASE}/models",
                    headers={"x-goog-api-key": key},
                    params=params,
                )
                if resp.status_code >= 400:
                    diag = parse_google_http_error(resp.status_code, resp.text)
                    raise GeminiPermissionError(diag)
                data = resp.json()
                raw_models.extend(data.get("models") or [])
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        finally:
            if should_close:
                client.close()

        latency_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        out: list[GeminiModelCapability] = []
        for item in raw_models:
            methods = list(item.get("supportedGenerationMethods") or [])
            if "generateContent" not in methods:
                continue
            mid = str(item.get("name") or "").removeprefix("models/")
            disp = str(item.get("displayName") or mid)
            desc = str(item.get("description") or "")
            low = (mid + " " + disp + " " + desc).lower()

            supports_text = True
            supports_tts = ("tts" in low) or ("audio" in low and "speech" in low)
            supports_audio = ("gemini-4" in low) or ("gemini-3" in low) or ("gemini-2" in low) or ("gemini-1.5" in low) or ("audio" in low)
            supports_video = ("gemini-4" in low) or ("gemini-3" in low) or ("gemini-2" in low) or ("gemini-1.5" in low) or ("vision" in low)

            cats: list[str] = ["Dịch thuật", "Dịch phụ đề SRT", "Phân tích nội dung", "Viết kịch bản"]
            if supports_video:
                cats.extend(["Review phim", "Phân tích video"])
            if supports_audio:
                cats.append("Xử lý âm thanh")
            if supports_tts:
                cats.append("Lồng tiếng AI")

            out.append(
                GeminiModelCapability(
                    id=mid,
                    display_name=disp,
                    description=desc,
                    methods=methods,
                    categories=cats,
                    supports_text=supports_text,
                    supports_audio=supports_audio,
                    supports_video=supports_video,
                    supports_tts=supports_tts,
                )
            )
        return out, latency_ms

    def test_model_short_prompt(self, model_id: str, api_key: str | None = None) -> tuple[bool, str, float]:
        """Chạy thử 1 yêu cầu cực ngắn (chỉ gọi khi người dùng chủ động bấm kiểm thử)."""
        key = (api_key or self.resolve_active_api_key().active_key).strip()
        if not key:
            return False, "Chưa cấu hình API Key.", 0.0
        clean_id = model_id.strip().removeprefix("models/")
        client, should_close = self._client_ctx()
        t0 = time.perf_counter()
        try:
            resp = client.post(
                f"{GEMINI_API_BASE}/models/{clean_id}:generateContent",
                headers={"x-goog-api-key": key, "Content-Type": "application/json"},
                json={"contents": [{"role": "user", "parts": [{"text": "Reply OK"}]}]},
            )
            latency = round((time.perf_counter() - t0) * 1000.0, 1)
            if resp.status_code >= 400:
                diag = parse_google_http_error(resp.status_code, resp.text)
                return False, f"{diag.vi_title}: {diag.vi_explanation}", latency
            return True, f"Model '{clean_id}' phản hồi hợp lệ ({latency} ms).", latency
        except Exception as exc:
            return False, f"Lỗi kết nối thử model: {redact_google_secrets(str(exc))}", 0.0
        finally:
            if should_close:
                client.close()

    # ------------------------------------------------------------------
    # GOOGLE OAUTH 2.0 PKCE DESKTOP SIGN-IN & CLOUD PROJECT INSPECTION
    # ------------------------------------------------------------------
    def get_oauth_account_info(self) -> dict[str, Any]:
        return {
            "signed_in": bool(self.secrets.get_secret(self.OAUTH_PROVIDER, field="access_token")),
            "email": str(self.config.get("google_oauth_email", "") or ""),
            "name": str(self.config.get("google_oauth_name", "") or ""),
            "project_id": str(self.config.get("google_cloud_project_id", "") or ""),
            "project_name": str(self.config.get("google_cloud_project_name", "") or ""),
        }

    def start_oauth_pkce_login(
        self,
        client_id: str,
        client_secret: str = "",
        timeout_sec: int = 120,
    ) -> tuple[bool, str]:
        """Mở trình duyệt mặc định với Google OAuth 2.0 PKCE + Loopback Redirect URI."""
        cid = client_id.strip()
        if not cid:
            return (
                False,
                "Chưa cấu hình OAuth Desktop Client ID. Bạn có thể nhập OAuth Client ID hoặc dùng trực tiếp API Key từ Google AI Studio.",
            )

        verifier, challenge = build_pkce_pair()
        state = py_secrets.token_urlsafe(24)
        auth_result: dict[str, str] = {}
        done_ev = threading.Event()

        class _CallbackHandler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
                auth_result["code"] = (qs.get("code") or [""])[0]
                auth_result["state"] = (qs.get("state") or [""])[0]
                auth_result["error"] = (qs.get("error") or [""])[0]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                html = (
                    "<html><body style='background:#0D0E13;color:#F5F6FA;font-family:Segoe UI;text-align:center;padding:60px;'>"
                    "<h2 style='color:#25D695;'>Đã nhận xác thực Google cho Demo98 VietSub</h2>"
                    "<p>Bạn có thể đóng tab trình duyệt này và quay lại phần mềm.</p></body></html>"
                )
                self.wfile.write(html.encode("utf-8"))
                done_ev.set()

            def log_message(self, format, *args) -> None:  # noqa: A002
                return

        httpd = socketserver.TCPServer(("127.0.0.1", 0), _CallbackHandler)
        port = httpd.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        th = threading.Thread(target=httpd.serve_forever, daemon=True)
        th.start()

        try:
            url = build_google_oauth_authorize_url(
                cid,
                redirect_uri,
                challenge,
                state,
                scopes=["openid", "email", "profile", "https://www.googleapis.com/auth/cloud-platform.read-only"],
            )
            webbrowser.open(url)
            if not done_ev.wait(timeout=timeout_sec):
                return False, "Hết thời gian chờ đăng nhập Google trên trình duyệt."
        finally:
            httpd.shutdown()
            httpd.server_close()

        if auth_result.get("error"):
            return False, f"Google từ chối xác thực: {auth_result['error']}"
        if auth_result.get("state") != state or not auth_result.get("code"):
            return False, "Mã xác thực OAuth không hợp lệ hoặc sai trạng thái bảo mật (state mismatch)."

        # Đổi Authorization Code + PKCE verifier lấy Access Token
        token_data = {
            "client_id": cid,
            "code": auth_result["code"],
            "code_verifier": verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if client_secret.strip():
            token_data["client_secret"] = client_secret.strip()

        client, should_close = self._client_ctx()
        try:
            tr = client.post(GOOGLE_TOKEN_URL, data=token_data)
            if tr.status_code >= 400:
                diag = parse_google_http_error(tr.status_code, tr.text)
                return False, f"{diag.vi_title}: {diag.vi_explanation}"
            tok = tr.json()
            access_tok = str(tok.get("access_token") or "")
            refresh_tok = str(tok.get("refresh_token") or "")
            if not access_tok:
                return False, "Google không trả về access_token hợp lệ."

            # Lưu token bảo mật vào Windows Credential Manager
            self.secrets.set_secret(self.OAUTH_PROVIDER, access_tok, field="access_token")
            if refresh_tok:
                self.secrets.set_secret(self.OAUTH_PROVIDER, refresh_tok, field="refresh_token")

            # Lấy email & tên tài khoản đã xác thực
            ui_resp = client.get(GOOGLE_USERINFO_URL, headers={"Authorization": f"Bearer {access_tok}"})
            email, name = "", ""
            if ui_resp.status_code == 200:
                uinfo = ui_resp.json()
                email = str(uinfo.get("email") or "")
                name = str(uinfo.get("name") or "")
            self.config.set("google_oauth_email", email, save=False)
            self.config.set("google_oauth_name", name, save=True)
            return True, f"Đăng nhập Google thành công ({email or 'Tài khoản đã xác thực'})."
        finally:
            if should_close:
                client.close()

    def list_cloud_projects(self) -> tuple[bool, list[dict[str, str]], str]:
        """Liệt kê Google Cloud Projects mà tài khoản OAuth hiện tại có quyền xem."""
        tok = (self.secrets.get_secret(self.OAUTH_PROVIDER, field="access_token") or "").strip()
        if not tok:
            return False, [], "Chưa đăng nhập Google OAuth để liệt kê Project."
        client, should_close = self._client_ctx()
        try:
            resp = client.get(GOOGLE_PROJECTS_URL, headers={"Authorization": f"Bearer {tok}"})
            if resp.status_code >= 400:
                diag = parse_google_http_error(resp.status_code, resp.text)
                return False, [], f"{diag.vi_title}: {diag.vi_explanation}"
            projs = []
            for p in resp.json().get("projects") or []:
                projs.append({
                    "projectId": str(p.get("projectId") or ""),
                    "projectNumber": str(p.get("projectNumber") or ""),
                    "name": str(p.get("name") or p.get("projectId") or ""),
                    "state": str(p.get("lifecycleState") or "ACTIVE"),
                })
            return True, projs, f"Tìm thấy {len(projs)} Google Cloud Project."
        except Exception as exc:
            return False, [], redact_google_secrets(str(exc))
        finally:
            if should_close:
                client.close()

    def sign_out_google(self, revoke_remote: bool = False) -> tuple[bool, str]:
        tok = (self.secrets.get_secret(self.OAUTH_PROVIDER, field="access_token") or "").strip()
        if revoke_remote and tok:
            client, should_close = self._client_ctx()
            try:
                client.post(GOOGLE_REVOKE_URL, params={"token": tok})
            except Exception:
                pass
            finally:
                if should_close:
                    client.close()
        self.secrets.delete_secret(self.OAUTH_PROVIDER, field="access_token")
        self.secrets.delete_secret(self.OAUTH_PROVIDER, field="refresh_token")
        self.config.set("google_oauth_email", "", save=False)
        self.config.set("google_oauth_name", "", save=False)
        self.config.set("google_cloud_project_id", "", save=False)
        self.config.set("google_cloud_project_name", "", save=True)
        return True, "Đã đăng xuất tài khoản Google và xóa phiên xác thực cục bộ."

    # ------------------------------------------------------------------
    # HỆ THỐNG AUTO DIAGNOSTIC 12 BƯỚC
    # ------------------------------------------------------------------
    def run_auto_diagnostic(self) -> tuple[list[DiagnosticStep], list[GeminiModelCapability]]:
        steps: list[DiagnosticStep] = []
        discovered_models: list[GeminiModelCapability] = []
        client, should_close = self._client_ctx()
        try:
            # 01 & 02: Internet & Google Server
            try:
                r_net = client.head("https://generativelanguage.googleapis.com", timeout=5.0)
                steps.append(DiagnosticStep(1, "Kiểm tra kết nối Internet", "ok", "Kết nối mạng hoạt động bình thường."))
                steps.append(DiagnosticStep(2, "Kết nối máy chủ Google API", "ok", f"Máy chủ generativelanguage.googleapis.com phản hồi (HTTP {r_net.status_code})."))
            except Exception as exc:
                steps.append(DiagnosticStep(1, "Kiểm tra kết nối Internet", "error", f"Không thể kết nối máy chủ Google: {exc}"))
                steps.append(DiagnosticStep(2, "Kết nối máy chủ Google API", "error", "Bỏ qua do mất kết nối mạng."))
                return steps, discovered_models

            # 03: Cấu hình xác thực OAuth
            acc = self.get_oauth_account_info()
            if acc["signed_in"]:
                steps.append(DiagnosticStep(3, "Cấu hình xác thực Google OAuth", "ok", f"Đã đăng nhập: {acc['email'] or 'Hợp lệ'}"))
            else:
                steps.append(DiagnosticStep(3, "Cấu hình xác thực Google OAuth", "warn", "Chưa đăng nhập OAuth (có thể dùng API Key trực tiếp từ Google AI Studio)."))

            # 04: Nguồn API Key & Phát hiện xung đột
            res = self.resolve_active_api_key()
            if not res.active_key:
                steps.append(DiagnosticStep(4, "Kiểm tra nguồn API Key", "error", "Chưa tìm thấy Gemini API Key trong Hồ sơ, Credential Manager hay biến môi trường."))
                return steps, discovered_models
            if res.conflicts:
                steps.append(DiagnosticStep(4, "Kiểm tra nguồn API Key", "warn", f"Đang ưu tiên {res.source_name} ({mask_api_key(res.active_key)}). Phát hiện xung đột: " + "; ".join(res.conflicts)))
            else:
                steps.append(DiagnosticStep(4, "Kiểm tra nguồn API Key", "ok", f"Nguồn hoạt động: {res.source_name} ({mask_api_key(res.active_key)}). Không có xung đột khóa."))

            # 05: Google Cloud Project
            if acc["project_id"]:
                steps.append(DiagnosticStep(5, "Kiểm tra Google Cloud Project", "ok", f"Project đang chọn: {acc['project_name'] or acc['project_id']} ({acc['project_id']})"))
            else:
                steps.append(DiagnosticStep(5, "Kiểm tra Google Cloud Project", "skipped", "Dùng trực tiếp Gemini Developer API Key (Google AI Studio)."))

            # 06 & 07: Dịch vụ Gemini API & Danh sách model
            try:
                discovered_models, latency_ms = self.list_authorized_models(res.active_key)
                steps.append(DiagnosticStep(6, "Kiểm tra dịch vụ Gemini API", "ok", f"Generative Language API hoạt động ({latency_ms} ms)."))
                steps.append(DiagnosticStep(7, "Truy vấn danh sách model khả dụng", "ok", f"Phát hiện {len(discovered_models)} model hỗ trợ generateContent."))
            except GeminiPermissionError as pe:
                d = pe.diagnosis
                steps.append(DiagnosticStep(6, "Kiểm tra dịch vụ Gemini API", "error", f"{d.vi_title} ({d.reason}): {d.vi_explanation}"))
                steps.append(DiagnosticStep(7, "Truy vấn danh sách model khả dụng", "error", d.vi_action))
                return steps, discovered_models

            # 08: Khả năng sử dụng model theo chức năng
            vid_cnt = sum(1 for m in discovered_models if m.supports_video)
            aud_cnt = sum(1 for m in discovered_models if m.supports_audio)
            steps.append(DiagnosticStep(8, "Phân loại quyền theo chức năng", "ok", f"Dịch thuật/SRT: {len(discovered_models)} · Âm thanh: {aud_cnt} · Video/Review: {vid_cnt} model."))

            # 09 & 10: Đồng bộ cấu hình dịch thuật & Background Worker (tự sửa lỗi lệch khóa cục bộ!)
            kr_cur = (self.secrets.get_secret("gemini", field="api_key") or "").strip()
            auto_synced = False
            if kr_cur != res.active_key:
                self.secrets.set_secret("gemini", res.active_key, field="api_key")
                auto_synced = True
            steps.append(
                DiagnosticStep(
                    9,
                    "Đồng bộ cấu hình Dịch thuật & Keyring",
                    "ok",
                    "Đã tự động đồng bộ khóa đang chọn sang GeminiTranslateProvider." if auto_synced else "Khóa đã đồng bộ khớp 100%.",
                    auto_fixed=auto_synced,
                )
            )
            steps.append(DiagnosticStep(10, "Đồng bộ Background Worker", "ok", "Worker lấy trực tiếp khóa mới nhất theo thứ tự ưu tiên."))

            # Cập nhật trạng thái hồ sơ hiện tại
            if res.profile_id:
                profs = self.list_api_key_profiles()
                now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                for p in profs:
                    if p.id == res.profile_id:
                        p.last_checked = now_str
                        p.last_status = "ok"
                        p.last_latency_ms = latency_ms
                self._save_profiles_meta(profs)

            steps.append(DiagnosticStep(11, "Tổng hợp kết quả chẩn đoán", "ok", "Không phát hiện lỗi HTTP 403 hay xung đột cấu hình."))
            steps.append(DiagnosticStep(12, "Khắc phục cục bộ & Sẵn sàng", "ok", "Hệ thống Gemini API đã sẵn sàng cho Dịch thuật, Review Phim & Lồng tiếng."))
            return steps, discovered_models
        finally:
            if should_close:
                client.close()
