"""DM Tool • Official Sign in with ChatGPT (SIWC) OAuth/OIDC + PKCE S256 & Responses API Translator.
Reference: https://developers.openai.com/siwc/token-sharing-open-source/sign-in
- Official OpenAI OIDC Discovery (https://auth.openai.com/.well-known/openid-configuration)
- Dynamic Open-Source Client Registration (client_id=dynamic_agent_client, agent_name_hint='DM Tool', stable ext_agent_host_id)
- PKCE S256 + state + nonce + ID token verification + granted scope verification (chatgpt.tokens.use.direct)
- Windows DPAPI encrypted token storage (NEVER plaintext JSON, NEVER in project files or logs)
- Official GET /v1/models discovery & POST /v1/responses (store=false, stream=true, commit ONLY on response.completed)
- Context-aware Chinese -> Vietnamese cinematic translation with separate translatedText + dubbingText & optional AI Review."""
import base64
import ctypes
from ctypes import wintypes
import hashlib
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
import uuid
import webbrowser

try:
    import requests as _requests
    from requests.adapters import HTTPAdapter as _HTTPAdapter
except Exception:
    _requests = None; _HTTPAdapter = None

# ── OFFICIAL OPENAI SIWC / OIDC ENDPOINTS ────────────────────────────────────
OIDC_ISSUER = 'https://auth.openai.com'
OIDC_DISCOVERY_URL = 'https://auth.openai.com/.well-known/openid-configuration'
DEFAULT_AUTH_ENDPOINT = 'https://auth.openai.com/api/accounts/authorize'
DEFAULT_TOKEN_ENDPOINT = 'https://auth.openai.com/api/accounts/oauth/token'
DEFAULT_REVOKE_ENDPOINT = 'https://auth.openai.com/api/accounts/oauth/revoke'
DEFAULT_USERINFO_ENDPOINT = 'https://auth.openai.com/api/accounts/oauth/userinfo'
OPENAI_API_BASE = 'https://api.openai.com/v1'
OPENAI_RESOURCE = 'https://api.openai.com/v1'
CHATGPT_QUOTA_URL = 'https://chatgpt.com/#settings/DataControls'

DYNAMIC_CLIENT_ID = 'dynamic_agent_client'
AGENT_NAME_HINT = 'DM Tool'
REQUIRED_PLAN_SCOPE = 'chatgpt.tokens.use.direct'
REQUESTED_SCOPES = (
    'openid',
    'profile',
    'email',
    'offline_access',
    'resource.invoke',
    'chatgpt.tokens.use.direct',
)

DM_DIR = Path.home() / '.dm_editor'
HOST_ID_PATH = DM_DIR / 'chatgpt_host_id.txt'
SESSION_DPAPI_PATH = DM_DIR / 'chatgpt_oauth_session.dpapi'
MODELS_CACHE_PATH = DM_DIR / 'chatgpt_models_cache.json'

# Account status constants (§02)
STATUS_SIGNED_OUT = 'Chưa đăng nhập'
STATUS_SIGNED_IN = 'Đã đăng nhập'
STATUS_PLAN_AUTHORIZED = 'Đã cho phép sử dụng gói ChatGPT'
STATUS_NEEDS_CONSENT = 'Cần cấp quyền'
STATUS_QUOTA_EXCEEDED = 'Hết hạn mức'
STATUS_REAUTH_REQUIRED = 'Cần đăng nhập lại'

# ChatGPT translation demand presets (§05) — dynamically mapped to real available account models
CHATGPT_PRESETS = (
    'ChatGPT – Cân bằng',
    'ChatGPT – Dịch nhanh',
    'ChatGPT – Dịch chuyên sâu',
    'ChatGPT – Kiểm duyệt',
)

# Official System Prompt for Chinese -> Vietnamese cinematic translation (§08)
CINEMATIC_TRANSLATION_INSTRUCTIONS = """Bạn là biên dịch viên phim Trung – Việt chuyên nghiệp.
Hãy dịch lời thoại sang tiếng Việt tự nhiên, chân thật, đúng sắc thái và bối cảnh.

NGUYÊN TẮC BẮT BUỘC:
1. Không dịch từng chữ máy móc.
2. Không thay đổi ý nghĩa lời thoại gốc.
3. Không tự sáng tác tình tiết.
4. Không bỏ sót câu hoặc ý quan trọng.
5. Dùng ngôn ngữ giao tiếp tự nhiên.
6. Giữ đúng tâm trạng nhân vật.
7. Nhất quán tên riêng và cách xưng hô.
8. Phân biệt lịch sự, thân thiết, tức giận, mỉa mai và hài hước.
9. Tôn trọng bối cảnh hiện đại/cổ trang.
10. Giữ số liệu và thuật ngữ chính xác.

Cách xưng hô phải dựa vào bằng chứng trong ngữ cảnh và hồ sơ nhân vật.
Không suy đoán quan hệ khi chưa đủ dữ liệu; nếu chưa rõ hãy đặt needsReview=true và ghi rõ lý do vào reviewReason.

Tạo hai nội dung riêng cho MỖI câu:
- translatedText: Bản dịch tiếng Việt sắc nét hiển thị phụ đề trên video.
- dubbingText: Lời đọc lồng tiếng tự nhiên, gọn gàng phù hợp thời lượng thoại mà KHÔNG cắt mất ý hay chi tiết quan trọng.

CHỈ trả về JSON hợp lệ đúng cấu trúc:
{
  "cues": [
    {
      "cueId": "ID_GOC",
      "translatedText": "Bản dịch tiếng Việt",
      "dubbingText": "Lời đọc tự nhiên",
      "needsReview": false,
      "reviewReason": ""
    }
  ]
}
Bảo toàn tuyệt đối mọi cueId đầu vào, KHÔNG thêm hoặc bỏ sót cue nào."""

CINEMATIC_REVIEW_INSTRUCTIONS = """Bạn là biên tập viên kiểm duyệt bản dịch phim Trung – Việt chuyên nghiệp.
Kiểm tra từng câu dịch đối chiếu với nguyên bản tiếng Trung và ngữ cảnh:
- Thiếu câu hoặc sót ý.
- Sai nghĩa hoặc dịch máy móc.
- Câu còn sót ký tự tiếng Trung.
- Sai tên riêng, sai xưng hô, sai số liệu.
- Diễn đạt gượng ép hoặc câu lồng tiếng quá dài so với thời lượng.

Chỉ sửa các câu thực sự có vấn đề; câu đã chuẩn thì giữ nguyên.
Trả về đúng định dạng JSON {"cues": [{"cueId", "translatedText", "dubbingText", "needsReview", "reviewReason"}]}."""


def redact_oauth_secret(text, *secrets_to_hide):
    """Ensure OAuth access/refresh/ID tokens NEVER appear in logs, UI alerts, or exceptions (§04)."""
    out = str(text or '')
    for sec in secrets_to_hide:
        if sec and len(str(sec)) >= 8:
            out = out.replace(str(sec), '[REDACTED_TOKEN]')
    # Redact JWTs and Bearer tokens
    out = re.sub(r'eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{5,}', '[REDACTED_JWT]', out)
    out = re.sub(r'Bearer\s+[A-Za-z0-9._\-~+/]+=*', 'Bearer [REDACTED_TOKEN]', out, flags=re.IGNORECASE)
    return out


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')


def _b64url_decode(s: str) -> bytes:
    pad = '=' * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def generate_pkce_pair():
    """Generate RFC 7636 PKCE verifier + S256 challenge."""
    verifier = _b64url_encode(secrets.token_bytes(32))
    challenge = _b64url_encode(hashlib.sha256(verifier.encode('ascii')).digest())
    return verifier, challenge


def decode_jwt_payload_unverified(jwt_str: str) -> dict:
    """Decode JWT header & payload segments safely for claim validation."""
    parts = (jwt_str or '').split('.')
    if len(parts) != 3:
        raise ValueError('ID Token không đúng định dạng JWT 3 phần.')
    payload = json.loads(_b64url_decode(parts[1]).decode('utf-8'))
    if not isinstance(payload, dict):
        raise ValueError('Payload ID Token không hợp lệ.')
    return payload


def verify_id_token_claims(id_token: str, expected_nonce: str, expected_client_id: str, expected_issuer=OIDC_ISSUER):
    """Verify OIDC ID token issuer, nonce, audience (client_id), and expiration (§03)."""
    claims = decode_jwt_payload_unverified(id_token)
    iss = str(claims.get('iss') or '').rstrip('/')
    if iss != expected_issuer.rstrip('/'):
        raise ValueError(f'ID Token issuer không khớp ({iss}).')
    nonce = str(claims.get('nonce') or '')
    if expected_nonce and not hmac.compare_digest(nonce, expected_nonce):
        raise ValueError('ID Token nonce không khớp — hủy phiên để bảo mật.')
    aud = claims.get('aud')
    aud_list = aud if isinstance(aud, list) else ([aud] if aud else [])
    if expected_client_id and expected_client_id != DYNAMIC_CLIENT_ID and expected_client_id not in aud_list:
        raise ValueError('ID Token audience không khớp client_id của DM Tool.')
    exp = float(claims.get('exp') or 0)
    if exp and time.time() > exp + 60:
        raise ValueError('ID Token đã hết hạn.')
    return claims


# ── WINDOWS DPAPI ENCRYPTED SESSION STORE (§04) ──────────────────────────────
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [('cbData', wintypes.DWORD), ('pbData', ctypes.POINTER(ctypes.c_char))]


class ChatGPTSessionStore:
    """Persists stable host ID and DPAPI-encrypted OAuth tokens (NEVER plaintext JSON)."""

    @staticmethod
    def _dpapi_protect(raw_bytes: bytes) -> bytes:
        blob_in = _DATA_BLOB(len(raw_bytes), ctypes.create_string_buffer(raw_bytes, len(raw_bytes)))
        blob_out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), 'DMToolChatGPTOAuth', None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise OSError('Windows DPAPI CryptProtectData failed')
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)

    @staticmethod
    def _dpapi_unprotect(enc_bytes: bytes) -> bytes:
        blob_in = _DATA_BLOB(len(enc_bytes), ctypes.create_string_buffer(enc_bytes, len(enc_bytes)))
        blob_out = _DATA_BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise OSError('Windows DPAPI CryptUnprotectData failed')
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)

    @classmethod
    def get_or_create_host_id(cls, path=None) -> str:
        """Stable machine host ID (urn:uuid:...) persisted across restarts (§03)."""
        p = Path(path or HOST_ID_PATH)
        if p.is_file():
            val = p.read_text(encoding='utf-8').strip()
            if val:
                return val
        hid = f'urn:uuid:{uuid.uuid4()}'
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix('.tmp')
        tmp.write_text(hid, encoding='utf-8')
        tmp.replace(p)
        return hid

    @classmethod
    def save_session(cls, data: dict, path=None) -> str:
        p = Path(path or SESSION_DPAPI_PATH)
        raw = json.dumps(data, ensure_ascii=False).encode('utf-8')
        if os.name == 'nt':
            enc = cls._dpapi_protect(raw)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix('.tmp')
            tmp.write_bytes(enc)
            tmp.replace(p)
            return 'Windows DPAPI'
        import keyring
        keyring.set_password('DMTool_ChatGPT_OAuth', 'session', raw.decode('utf-8'))
        return 'System Keyring'

    @classmethod
    def load_session(cls, path=None) -> dict:
        p = Path(path or SESSION_DPAPI_PATH)
        if os.name == 'nt' and p.is_file():
            try:
                raw = cls._dpapi_unprotect(p.read_bytes()).decode('utf-8')
                data = json.loads(raw)
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}
        if os.name != 'nt':
            try:
                import keyring
                raw = keyring.get_password('DMTool_ChatGPT_OAuth', 'session')
                if raw:
                    data = json.loads(raw)
                    return data if isinstance(data, dict) else {}
            except Exception:
                pass
        return {}

    @classmethod
    def clear_session(cls, path=None):
        p = Path(path or SESSION_DPAPI_PATH)
        if p.is_file():
            p.unlink(missing_ok=True)
        if os.name != 'nt':
            try:
                import keyring
                keyring.delete_password('DMTool_ChatGPT_OAuth', 'session')
            except Exception:
                pass


# ── ERROR CLASSIFIER ─────────────────────────────────────────────────────────
class ChatGPTOAuthError(RuntimeError):
    def __init__(self, message, status_code=0, kind='error'):
        super().__init__(redact_oauth_secret(message))
        self.status_code = status_code
        self.kind = kind  # 'quota' | 'reauth' | 'consent' | 'network' | 'stream' | 'error'


def classify_openai_error(status_code: int, body_text: str, token='') -> ChatGPTOAuthError:
    low = (body_text or '').lower()
    clean_msg = redact_oauth_secret(body_text[:280], token)
    if status_code == 429 or any(k in low for k in ('insufficient_quota', 'quota', 'usage_limit', 'rate_limit', 'plan_limit')):
        return ChatGPTOAuthError(
            'Tài khoản ChatGPT đã hết hạn mức sử dụng gói hiện tại. Vui lòng kiểm tra hạn mức trên ChatGPT (DM Tool không tự chuyển sang API có phí).',
            status_code=status_code or 429, kind='quota',
        )
    if status_code == 401 or 'invalid_token' in low or 'expired' in low or 'invalid_grant' in low:
        return ChatGPTOAuthError(
            'Phiên đăng nhập ChatGPT đã hết hạn hoặc bị thu hồi. Vui lòng đăng nhập lại bằng "Continue with ChatGPT".',
            status_code=status_code or 401, kind='reauth',
        )
    if status_code == 403 or 'insufficient_scope' in low or 'consent' in low:
        return ChatGPTOAuthError(
            'Tài khoản chưa cấp quyền sử dụng gói ChatGPT (chatgpt.tokens.use.direct). Vui lòng đăng nhập và cho phép quyền này.',
            status_code=status_code or 403, kind='consent',
        )
    return ChatGPTOAuthError(f'Lỗi OpenAI ({status_code}): {clean_msg}', status_code=status_code, kind='error')


# ── MAIN PROVIDER: SIGN IN WITH CHATGPT + MODELS + RESPONSES SSE ─────────────
class ChatGPTAccountProvider:
    """Manages official Sign in with ChatGPT OAuth/PKCE session, real /v1/models discovery,
    and /v1/responses streaming translation without requiring any API key."""

    def __init__(self, session_path=None, host_id_path=None, models_cache_path=None):
        self.session_path = Path(session_path or SESSION_DPAPI_PATH)
        self.host_id_path = Path(host_id_path or HOST_ID_PATH)
        self.models_cache_path = Path(models_cache_path or MODELS_CACHE_PATH)
        self.host_id = ChatGPTSessionStore.get_or_create_host_id(self.host_id_path)
        self.oidc = {
            'issuer': OIDC_ISSUER,
            'authorization_endpoint': DEFAULT_AUTH_ENDPOINT,
            'token_endpoint': DEFAULT_TOKEN_ENDPOINT,
            'revocation_endpoint': DEFAULT_REVOKE_ENDPOINT,
            'userinfo_endpoint': DEFAULT_USERINFO_ENDPOINT,
        }
        self.session = ChatGPTSessionStore.load_session(self.session_path)
        self.models = self._load_models_cache()
        self.status_override = ''  # e.g. STATUS_QUOTA_EXCEEDED or STATUS_REAUTH_REQUIRED
        self._active_server = None
        self._http = None
        if _requests is not None and _HTTPAdapter is not None:
            sess = _requests.Session()
            ad = _HTTPAdapter(pool_connections=6, pool_maxsize=12)
            sess.mount('https://', ad)
            sess.mount('http://', ad)
            self._http = sess

    # ── Status & Capability Properties (§02) ─────────────────────────────────
    @property
    def is_signed_in(self) -> bool:
        return bool(self.session.get('access_token') or self.session.get('refresh_token'))

    @property
    def granted_scopes(self) -> set:
        raw = self.session.get('scope') or ''
        return {s.strip() for s in raw.split() if s.strip()}

    @property
    def has_plan_permission(self) -> bool:
        return bool(self.is_signed_in and REQUIRED_PLAN_SCOPE in self.granted_scopes)

    @property
    def account_label(self) -> str:
        if not self.is_signed_in:
            return 'Chưa đăng nhập'
        email = self.session.get('email') or ''
        name = self.session.get('name') or ''
        if name and email:
            return f'{name} ({email})'
        return email or name or 'Tài khoản ChatGPT'

    def get_status(self) -> str:
        if self.status_override:
            return self.status_override
        if not self.is_signed_in:
            return STATUS_SIGNED_OUT
        if not self.has_plan_permission:
            return STATUS_NEEDS_CONSENT
        return STATUS_PLAN_AUTHORIZED

    def can_translate(self):
        st = self.get_status()
        if st == STATUS_PLAN_AUTHORIZED:
            return True, st
        return False, st

    # ── OIDC Discovery & Authorization URL (§03) ─────────────────────────────
    def discover_oidc(self, timeout=10) -> dict:
        try:
            req = Request(OIDC_DISCOVERY_URL, headers={'Accept': 'application/json', 'User-Agent': 'DMTool/2.3'})
            with urlopen(req, timeout=timeout) as resp:
                doc = json.loads(resp.read().decode('utf-8'))
            for k in ('issuer', 'authorization_endpoint', 'token_endpoint', 'revocation_endpoint', 'userinfo_endpoint'):
                if doc.get(k):
                    self.oidc[k] = doc[k]
        except Exception:
            pass
        return dict(self.oidc)

    def build_authorization_request(self, redirect_uri: str):
        """Build official SIWC PKCE S256 authorization URL + state/nonce/verifier."""
        verifier, challenge = generate_pkce_pair()
        state = _b64url_encode(secrets.token_bytes(24))
        nonce = _b64url_encode(secrets.token_bytes(24))
        issued_cid = (self.session.get('client_id') or '').strip()
        is_first_reg = not (issued_cid and issued_cid != DYNAMIC_CLIENT_ID)
        cid = DYNAMIC_CLIENT_ID if is_first_reg else issued_cid

        params = {
            'response_type': 'code',
            'client_id': cid,
            'redirect_uri': redirect_uri,
            'scope': ' '.join(REQUESTED_SCOPES),
            'resource': OPENAI_RESOURCE,
            'code_challenge': challenge,
            'code_challenge_method': 'S256',
            'state': state,
            'nonce': nonce,
            'ext_agent_host_id': self.host_id,
        }
        if is_first_reg:
            params['agent_name_hint'] = AGENT_NAME_HINT

        auth_url = f"{self.oidc['authorization_endpoint']}?{urlencode(params)}"
        return {
            'url': auth_url,
            'state': state,
            'nonce': nonce,
            'verifier': verifier,
            'client_id': cid,
            'redirect_uri': redirect_uri,
        }

    def start_browser_sign_in(self, timeout_s=240, on_url=None) -> dict:
        """Spin up local 127.0.0.1 loopback callback server, open system browser,
        wait for OAuth callback, verify state/nonce/ID token/scopes, and store tokens via DPAPI."""
        self.discover_oidc()
        result = {'params': None, 'error': None}
        done_ev = threading.Event()

        class _CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, _fmt, *_args):
                pass  # NEVER log OAuth callback URLs or query strings!

            def do_GET(self):
                parsed = urlparse(self.path)
                if parsed.path != '/callback':
                    self.send_response(404)
                    self.end_headers()
                    return
                q = {k: v[0] for k, v in parse_qs(parsed.query).items() if v}
                result['params'] = q
                ok = 'code' in q and 'error' not in q
                html = (
                    '<!doctype html><html><head><meta charset="utf-8"><title>DM Tool • ChatGPT</title></head>'
                    '<body style="font-family:Segoe UI,sans-serif;background:#1a1c22;color:#f1f5f9;display:flex;'
                    'align-items:center;justify-content:center;height:100vh;margin:0">'
                    '<div style="background:#262932;padding:28px 34px;border-radius:12px;border:1px solid #3c4252;text-align:center">'
                    f'<h2>{"✓ Đăng nhập ChatGPT thành công!" if ok else "✕ Đăng nhập chưa hoàn tất"}</h2>'
                    '<p style="color:#94a3b8">Bạn có thể đóng tab này và quay lại phần mềm DM Tool.</p>'
                    '</div></body></html>'
                ).encode('utf-8')
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                done_ev.set()

        srv = HTTPServer(('127.0.0.1', 0), _CallbackHandler)
        srv.timeout = 0.5
        port = srv.server_address[1]
        redirect_uri = f'http://127.0.0.1:{port}/callback'
        req_meta = self.build_authorization_request(redirect_uri)
        self._active_server = srv

        def _serve():
            deadline = time.monotonic() + timeout_s
            while not done_ev.is_set() and time.monotonic() < deadline:
                srv.handle_request()
            try:
                srv.server_close()
            except Exception:
                pass
            self._active_server = None

        th = threading.Thread(target=_serve, daemon=True)
        th.start()

        if on_url:
            on_url(req_meta['url'])
        webbrowser.open(req_meta['url'])

        if not done_ev.wait(timeout=timeout_s):
            raise ChatGPTOAuthError('Hết thời gian chờ đăng nhập từ trình duyệt. Hãy thử bấm "Continue with ChatGPT" lại.', kind='network')

        q = result['params'] or {}
        if q.get('error'):
            desc = q.get('error_description') or q.get('error')
            raise ChatGPTOAuthError(f'Đăng nhập bị từ chối: {desc}', kind='consent')

        return self.complete_authorization_callback(q, req_meta)

    def complete_authorization_callback(self, callback_params: dict, req_meta: dict) -> dict:
        """Verify state, exchange authorization code with PKCE verifier, verify ID token & scopes, save DPAPI."""
        cb_state = (callback_params.get('state') or '').strip()
        if not cb_state or not hmac.compare_digest(cb_state, req_meta['state']):
            raise ChatGPTOAuthError('Xác minh OAuth state thất bại — hủy đăng nhập để bảo mật.', kind='reauth')

        code = (callback_params.get('code') or '').strip()
        if not code:
            raise ChatGPTOAuthError('Không nhận được mã ủy quyền (authorization code) từ OpenAI.', kind='error')

        issued_client_id = (callback_params.get('client_id') or req_meta['client_id']).strip()
        token_payload = {
            'grant_type': 'authorization_code',
            'code': code,
            'redirect_uri': req_meta['redirect_uri'],
            'client_id': issued_client_id,
            'code_verifier': req_meta['verifier'],
            'resource': OPENAI_RESOURCE,
        }
        tok_resp = self._post_form(self.oidc['token_endpoint'], token_payload)
        return self._process_token_response(tok_resp, issued_client_id, expected_nonce=req_meta['nonce'])

    def _post_form(self, url: str, form_data: dict, timeout=20) -> dict:
        encoded = urlencode(form_data).encode('utf-8')
        req = Request(
            url, data=encoded, method='POST',
            headers={
                'Content-Type': 'application/x-www-form-urlencoded',
                'Accept': 'application/json',
                'User-Agent': 'DMTool/2.3',
            },
        )
        try:
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode('utf-8')
                return json.loads(raw) if raw.strip() else {}
        except HTTPError as exc:
            body = exc.read().decode('utf-8', 'replace')
            raise classify_openai_error(exc.code, body)
        except URLError as exc:
            raise ChatGPTOAuthError(f'Không thể kết nối tới máy chủ OpenAI: {exc.reason}', kind='network')

    def _process_token_response(self, tok_resp: dict, client_id: str, expected_nonce='') -> dict:
        access_token = (tok_resp.get('access_token') or '').strip()
        refresh_token = (tok_resp.get('refresh_token') or self.session.get('refresh_token') or '').strip()
        id_token = (tok_resp.get('id_token') or '').strip()
        final_cid = (tok_resp.get('client_id') or client_id or self.session.get('client_id') or '').strip()
        granted_scope = (tok_resp.get('scope') or self.session.get('scope') or '').strip()
        expires_in = int(tok_resp.get('expires_in') or 3600)

        if not access_token:
            raise ChatGPTOAuthError('Máy chủ không trả về access token hợp lệ.', kind='reauth')

        claims = {}
        if id_token:
            claims = verify_id_token_claims(id_token, expected_nonce, final_cid, self.oidc.get('issuer', OIDC_ISSUER))

        self.session = {
            'access_token': access_token,
            'refresh_token': refresh_token,
            'id_token': id_token,
            'client_id': final_cid,
            'scope': granted_scope,
            'expires_at': time.time() + max(60, expires_in - 30),
            'email': claims.get('email') or self.session.get('email') or '',
            'name': claims.get('name') or self.session.get('name') or '',
            'sub': claims.get('sub') or self.session.get('sub') or '',
            'host_id': self.host_id,
        }
        self.status_override = ''
        ChatGPTSessionStore.save_session(self.session, self.session_path)
        return {
            'status': self.get_status(),
            'account': self.account_label,
            'has_plan_permission': self.has_plan_permission,
            'scopes': sorted(self.granted_scopes),
        }

    def ensure_valid_access_token(self) -> str:
        """Return valid OAuth access token, refreshing automatically when near expiry (§04)."""
        if not self.is_signed_in:
            raise ChatGPTOAuthError('Chưa đăng nhập tài khoản ChatGPT.', kind='reauth')
        if not self.has_plan_permission:
            raise ChatGPTOAuthError(
                'Tài khoản chưa cấp quyền sử dụng gói ChatGPT (chatgpt.tokens.use.direct).', kind='consent'
            )
        exp = float(self.session.get('expires_at') or 0)
        if self.session.get('access_token') and time.time() < exp:
            return self.session['access_token']
        return self.refresh_access_token()

    def refresh_access_token(self) -> str:
        """Refresh OAuth access token via official token endpoint (§04)."""
        rt = (self.session.get('refresh_token') or '').strip()
        cid = (self.session.get('client_id') or '').strip()
        if not rt or not cid:
            self.status_override = STATUS_REAUTH_REQUIRED
            raise ChatGPTOAuthError('Không có refresh token — vui lòng đăng nhập lại ChatGPT.', kind='reauth')
        try:
            tok_resp = self._post_form(self.oidc['token_endpoint'], {
                'grant_type': 'refresh_token',
                'refresh_token': rt,
                'client_id': cid,
                'resource': OPENAI_RESOURCE,
            })
            self._process_token_response(tok_resp, cid, expected_nonce='')
            return self.session['access_token']
        except ChatGPTOAuthError as exc:
            if exc.kind == 'reauth':
                self.status_override = STATUS_REAUTH_REQUIRED
            raise

    def sign_out(self):
        """Revoke token at OpenAI revocation endpoint and wipe DPAPI session (§04)."""
        tok = (self.session.get('refresh_token') or self.session.get('access_token') or '').strip()
        cid = (self.session.get('client_id') or '').strip()
        if tok and cid:
            try:
                self._post_form(self.oidc['revocation_endpoint'], {'token': tok, 'client_id': cid}, timeout=8)
            except Exception:
                pass
        ChatGPTSessionStore.clear_session(self.session_path)
        self.session = {}
        self.models = []
        self.status_override = ''
        if self.models_cache_path.is_file():
            self.models_cache_path.unlink(missing_ok=True)

    # ── LIVE MODELS API DISCOVERY (§05) ──────────────────────────────────────
    def _load_models_cache(self) -> list:
        if self.models_cache_path.is_file():
            try:
                data = json.loads(self.models_cache_path.read_text(encoding='utf-8'))
                if isinstance(data, list):
                    return data
            except Exception:
                pass
        return []

    def _save_models_cache(self, models: list):
        self.models_cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.models_cache_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(models, ensure_ascii=False, indent=2), encoding='utf-8')
        tmp.replace(self.models_cache_path)

    @staticmethod
    def _is_usable_chat_model(model_id: str) -> bool:
        low = (model_id or '').lower()
        if not low:
            return False
        blocked = ('embedding', 'whisper', 'tts', 'dall-e', 'moderation', 'babbage', 'davinci', 'realtime', 'transcribe', 'image')
        if any(b in low for b in blocked):
            return False
        return low.startswith(('gpt-', 'o1', 'o3', 'o4', 'chatgpt-'))

    @staticmethod
    def model_supports_vision(model_id: str) -> bool:
        low = (model_id or '').lower()
        return any(k in low for k in ('gpt-5', 'gpt-4.1', 'gpt-4o', 'o3', 'o4', 'chatgpt-4o'))

    def fetch_available_models(self) -> list:
        """GET https://api.openai.com/v1/models using granted OAuth access token (§05)."""
        token = self.ensure_valid_access_token()
        req = Request(
            f'{OPENAI_API_BASE}/models',
            headers={
                'Authorization': f'Bearer {token}',
                'Accept': 'application/json',
                'User-Agent': 'DMTool/2.3',
            },
        )
        try:
            with urlopen(req, timeout=20) as resp:
                raw = json.loads(resp.read().decode('utf-8'))
        except HTTPError as exc:
            body = exc.read().decode('utf-8', 'replace')
            err = classify_openai_error(exc.code, body, token)
            if err.kind == 'quota':
                self.status_override = STATUS_QUOTA_EXCEEDED
            elif err.kind == 'reauth':
                self.status_override = STATUS_REAUTH_REQUIRED
            raise err
        except URLError as exc:
            raise ChatGPTOAuthError(f'Lỗi kết nối khi tải danh sách model: {exc.reason}', kind='network')

        items = []
        for row in raw.get('data', []):
            mid = (row.get('id') or '').strip()
            if not self._is_usable_chat_model(mid):
                continue
            disp = (row.get('display_name') or mid).strip()
            items.append({
                'id': mid,
                'display_name': disp,
                'vision': self.model_supports_vision(mid),
            })
        items.sort(key=lambda x: x['id'])
        self.models = items
        self._save_models_cache(items)
        return items

    def resolve_preset_model(self, preset_name: str) -> str:
        """Map the 4 ChatGPT presets ONLY to real models actually available on this account (§05)."""
        ids = [m['id'] for m in self.models]
        if not ids:
            return ''

        def _pick(preferences):
            for pref in preferences:
                if pref in ids:
                    return pref
            for pref in preferences:
                for mid in ids:
                    if mid.startswith(pref + '-'):
                        return mid
            return ids[0]

        if preset_name == 'ChatGPT – Dịch nhanh':
            return _pick(('gpt-5-nano', 'gpt-5-mini', 'gpt-4.1-mini', 'gpt-4o-mini', 'gpt-4.1-nano'))
        if preset_name == 'ChatGPT – Dịch chuyên sâu':
            return _pick(('gpt-5', 'gpt-4.1', 'o3', 'gpt-4o', 'chatgpt-4o-latest'))
        if preset_name == 'ChatGPT – Kiểm duyệt':
            return _pick(('o4-mini', 'o3', 'gpt-5', 'gpt-4.1', 'gpt-4o'))
        # Default: ChatGPT – Cân bằng
        return _pick(('gpt-5-mini', 'gpt-4.1', 'gpt-4o', 'gpt-4.1-mini', 'gpt-4o-mini'))

    # ── VIDEO FRAME EXTRACTION FOR OPTIONAL VISION ANALYSIS (§07) ────────────
    @staticmethod
    def extract_scene_frames_b64(video_path: str, timestamps_ms: list, max_frames=4) -> list:
        """Extract JPEG frames at exact scene timestamps for vision-capable ChatGPT models (§07)."""
        if not video_path or not Path(video_path).is_file() or not timestamps_ms:
            return []
        picked = timestamps_ms[:max_frames]
        out = []
        for ms in picked:
            sec = max(0.0, float(ms) / 1000.0)
            try:
                proc = subprocess.run(
                    [
                        'ffmpeg', '-v', 'error', '-ss', f'{sec:.3f}', '-i', str(video_path),
                        '-frames:v', '1', '-vf', 'scale=640:-2', '-q:v', '5', '-f', 'image2pipe', '-vcodec', 'mjpeg', '-',
                    ],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=8,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                if proc.returncode == 0 and proc.stdout:
                    out.append((ms, base64.b64encode(proc.stdout).decode('ascii')))
            except Exception:
                continue
        return out

    # ── OFFICIAL RESPONSES API STREAMING (store=false, stream=true) (§06) ────
    def _responses_stream(self, model_id: str, instructions: str, input_items, timeout=120) -> str:
        """POST https://api.openai.com/v1/responses with store=false, stream=true.
        Commits text ONLY when SSE event 'response.completed' is received (§06)."""
        token = self.ensure_valid_access_token()
        if not model_id:
            raise ChatGPTOAuthError('Chưa chọn model ChatGPT hợp lệ. Hãy bấm "Đồng bộ Models" trước.', kind='error')

        payload = {
            'model': model_id,
            'instructions': instructions,
            'input': input_items,
            'store': False,
            'stream': True,
        }
        headers = {
            'Authorization': f'Bearer {token}',
            'Content-Type': 'application/json',
            'Accept': 'text/event-stream',
            'User-Agent': 'DMTool/2.3',
        }

        completed = False
        chunks = []
        final_text = ''

        def _parse_sse_lines(line_iter):
            nonlocal completed, final_text
            cur_event = ''
            for raw_line in line_iter:
                line = raw_line.decode('utf-8', 'replace') if isinstance(raw_line, bytes) else str(raw_line)
                line = line.strip()
                if not line:
                    continue
                if line.startswith('event:'):
                    cur_event = line[6:].strip()
                    continue
                if not line.startswith('data:'):
                    continue
                data_s = line[5:].strip()
                if data_s == '[DONE]':
                    break
                try:
                    ev = json.loads(data_s)
                except Exception:
                    continue
                etype = ev.get('type') or cur_event
                if etype == 'response.output_text.delta':
                    chunks.append(ev.get('delta') or '')
                elif etype == 'response.output_text.done' and ev.get('text'):
                    final_text = ev['text']
                elif etype == 'response.completed':
                    completed = True
                    # Extract full text from completed response if deltas were absent
                    resp_obj = ev.get('response') or {}
                    if not chunks and not final_text:
                        for item in resp_obj.get('output', []):
                            for part in item.get('content', []):
                                if part.get('type') in ('output_text', 'text') and part.get('text'):
                                    chunks.append(part['text'])
                elif etype in ('response.failed', 'error'):
                    err_obj = (ev.get('response') or {}).get('error') or ev.get('error') or {}
                    raise classify_openai_error(500, json.dumps(err_obj, ensure_ascii=False), token)

        if _requests is not None:
            try:
                poster = self._http.post if getattr(self, '_http', None) is not None else _requests.post
                with poster(
                    f'{OPENAI_API_BASE}/responses', json=payload, headers=headers, stream=True, timeout=timeout
                ) as resp:
                    if resp.status_code >= 400:
                        err = classify_openai_error(resp.status_code, resp.text, token)
                        if err.kind == 'quota':
                            self.status_override = STATUS_QUOTA_EXCEEDED
                        elif err.kind == 'reauth':
                            self.status_override = STATUS_REAUTH_REQUIRED
                        raise err
                    _parse_sse_lines(resp.iter_lines())
            except ChatGPTOAuthError:
                raise
            except Exception as exc:
                raise ChatGPTOAuthError(f'Lỗi đường truyền Responses API: {redact_oauth_secret(exc, token)}', kind='network')
        else:
            req = Request(f'{OPENAI_API_BASE}/responses', data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
            try:
                with urlopen(req, timeout=timeout) as resp:
                    _parse_sse_lines(resp)
            except HTTPError as exc:
                body = exc.read().decode('utf-8', 'replace')
                err = classify_openai_error(exc.code, body, token)
                if err.kind == 'quota':
                    self.status_override = STATUS_QUOTA_EXCEEDED
                elif err.kind == 'reauth':
                    self.status_override = STATUS_REAUTH_REQUIRED
                raise err
            except URLError as exc:
                raise ChatGPTOAuthError(f'Lỗi kết nối Responses API: {exc.reason}', kind='network')

        if not completed:
            raise ChatGPTOAuthError(
                'Luồng dịch bị ngắt trước khi nhận response.completed — đã giữ nguyên dữ liệu gốc.', kind='stream'
            )
        return final_text or ''.join(chunks)

    # ── JSON VALIDATOR (§12) ─────────────────────────────────────────────────
    @staticmethod
    def parse_and_validate_cues_json(raw_text: str, expected_ids: list) -> dict:
        """Extract & strictly validate JSON cues output; NEVER return raw JSON to video (§12)."""
        txt = (raw_text or '').strip()
        if txt.startswith('```'):
            txt = re.sub(r'^```(?:json)?\s*', '', txt)
            txt = re.sub(r'\s*```$', '', txt)
        m = re.search(r'\{[\s\S]*\}', txt)
        if not m:
            raise ChatGPTOAuthError('Model không trả về dữ liệu JSON hợp lệ.', kind='error')
        try:
            obj = json.loads(m.group(0))
        except Exception as exc:
            raise ChatGPTOAuthError(f'Lỗi phân tích JSON phản hồi: {exc}', kind='error')
        rows = obj.get('cues')
        if not isinstance(rows, list):
            raise ChatGPTOAuthError('Phản hồi JSON thiếu mảng "cues".', kind='error')

        expected_set = set(expected_ids)
        valid = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            cid = str(row.get('cueId') or '').strip()
            if cid not in expected_set:
                continue
            tr = str(row.get('translatedText') or '').strip()
            dub = str(row.get('dubbingText') or tr).strip()
            if not tr:
                continue
            valid[cid] = {
                'cueId': cid,
                'translatedText': tr,
                'dubbingText': dub,
                'needsReview': bool(row.get('needsReview', False)),
                'reviewReason': str(row.get('reviewReason') or '').strip(),
            }
        missing = [cid for cid in expected_ids if cid not in valid]
        return {'valid': valid, 'missing': missing}

    # ── CONTEXT-AWARE TRANSLATION & OPTIONAL AI REVIEW (§08-§12) ─────────────
    def translate_cues(self, cues: list, model_id: str, context='', style_hint='',
                       target_lang='Tiếng Việt', prev_context=None, next_context=None,
                       confirmed_samples=None, frames_b64=None) -> dict:
        """Translate a batch of cues with story context, optional scene frames, and strict JSON validation."""
        expected_ids = [c['cueId'] for c in cues]
        payload_obj = {
            'targetLanguage': target_lang,
            'styleHint': style_hint,
            'storyAndCharacterContext': context,
            'previousCuesForContextOnly': prev_context or [],
            'cuesToTranslate': cues,
            'nextCuesForContextOnly': next_context or [],
            'confirmedTranslationExamples': confirmed_samples or [],
        }
        user_content = [
            {
                'type': 'input_text',
                'text': 'Dịch CHỈ các câu trong mảng "cuesToTranslate" theo đúng ngữ cảnh sau:\n'
                        + json.dumps(payload_obj, ensure_ascii=False),
            }
        ]
        # Attach extracted scene frames ONLY if user explicitly enabled & model supports vision (§07)
        if frames_b64 and self.model_supports_vision(model_id):
            for ts_ms, b64_jpg in frames_b64:
                user_content.append({
                    'type': 'input_text',
                    'text': f'[Khung hình tham chiếu tại mốc {ts_ms}ms]',
                })
                user_content.append({
                    'type': 'input_image',
                    'image_url': f'data:image/jpeg;base64,{b64_jpg}',
                })

        input_items = [{'role': 'user', 'content': user_content}]
        raw = self._responses_stream(model_id, CINEMATIC_TRANSLATION_INSTRUCTIONS, input_items)
        return self.parse_and_validate_cues_json(raw, expected_ids)

    def review_translation(self, rev_cues: list, model_id: str, context='') -> dict:
        """Optional post-translation audit pass (§11) — runs ONLY when explicitly enabled by user."""
        expected_ids = [c['cueId'] for c in rev_cues]
        payload_obj = {'storyAndCharacterContext': context, 'cuesToReview': rev_cues}
        input_items = [{
            'role': 'user',
            'content': [{'type': 'input_text', 'text': json.dumps(payload_obj, ensure_ascii=False)}],
        }]
        raw = self._responses_stream(model_id, CINEMATIC_REVIEW_INSTRUCTIONS, input_items)
        return self.parse_and_validate_cues_json(raw, expected_ids)
