from __future__ import annotations

import json
import re
from typing import Any

import httpx

from core.config_manager import ConfigManager
from core.gpu_manager import GPUManager
from core.models import (
    ConnectionCheckResult,
    ConnectionStatus,
    GlossaryEntry,
    ModelInfo,
    ProviderSpec,
    Segment,
    TranslateContext,
)
from core.secret_store import SecretStore
from providers.translate.base import TranslateProvider

DEFAULT_BRIDGE_URL = "http://127.0.0.1:2052"


class TranslateProviderError(RuntimeError):
    """Lỗi có phân loại HTTP rõ ràng từ nhà cung cấp dịch thuật."""

    def __init__(self, message: str, http_status: int = 500, retryable: bool = False, retry_after_sec: float = 0.0) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.retryable = retryable
        self.retry_after_sec = retry_after_sec


class TranslateAuthError(TranslateProviderError):
    """HTTP 401 — Phiên đăng nhập hết hạn, cần đăng nhập lại (KHÔNG retry)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, http_status=401, retryable=False)


class TranslatePermissionError(TranslateProviderError):
    """HTTP 403 / Permission Denied — Thiếu quyền tài khoản / Project / model (KHÔNG retry, tạm dừng tác vụ)."""

    def __init__(self, message: str) -> None:
        super().__init__(message, http_status=403, retryable=False)


class TranslateRateLimitError(TranslateProviderError):
    """HTTP 429 — Đạt giới hạn yêu cầu, cần chờ theo Retry-After."""

    def __init__(self, message: str, retry_after_sec: float = 15.0) -> None:
        super().__init__(message, http_status=429, retryable=True, retry_after_sec=retry_after_sec)


class TranslateTemporaryError(TranslateProviderError):
    """HTTP 500/502/503/504 — Lỗi kết nối hoặc máy chủ tạm thời (chỉ retry khi tạm thời)."""

    def __init__(self, message: str, http_status: int = 502) -> None:
        super().__init__(message, http_status=http_status, retryable=True)


class GeminiWebTranslateProvider(TranslateProvider):
    """Adapter dịch thuật chuẩn HVSub kết nối tới Local Gemini AI Studio Web Bridge (:2052)."""

    def __init__(
        self,
        spec: ProviderSpec,
        secrets: SecretStore,
        gpu_manager: GPUManager,
        config: ConfigManager,
    ) -> None:
        super().__init__(spec)
        self.secrets = secrets
        self.gpu_manager = gpu_manager
        self.config = config

    def _base_url(self) -> str:
        return str(self.spec.default_options.get("base_url") or DEFAULT_BRIDGE_URL).rstrip("/")

    def _timeout_sec(self) -> float:
        try:
            val = float(self.config.get("gemini_web_timeout_sec", 120.0))
            return max(30.0, min(300.0, val))
        except Exception:
            return 120.0

    def check_connection(self) -> ConnectionCheckResult:
        try:
            from connectors.gemini_web.server import start_background_server

            start_background_server(wait_ready_sec=2.0)
        except Exception:
            pass
        try:
            with httpx.Client(timeout=3.0) as cli:
                r = cli.get(f"{self._base_url()}/api/status")
                if r.status_code != 200:
                    return ConnectionCheckResult(
                        status=ConnectionStatus.ERROR,
                        message=f"Mất kết nối Web Bridge (HTTP {r.status_code}).",
                    )
                st = r.json()
                if st.get("logged_in") and st.get("verified_ready"):
                    return ConnectionCheckResult(
                        status=ConnectionStatus.CONNECTED,
                        message="Đã kết nối – Sẵn sàng dịch.",
                    )
                if st.get("logged_in"):
                    return ConnectionCheckResult(
                        status=ConnectionStatus.DISCONNECTED,
                        message="Đã có phiên đăng nhập · Bấm 'Kiểm tra kết nối' để xác minh quyền chạy model.",
                    )
                return ConnectionCheckResult(
                    status=ConnectionStatus.DISCONNECTED,
                    message="Chưa đăng nhập · Bấm 'Gemini Web' để đăng nhập Gemini (gemini.google.com).",
                )
        except Exception:
            return ConnectionCheckResult(
                status=ConnectionStatus.ERROR,
                message="Mất kết nối Web Bridge (127.0.0.1:2052).",
            )

    def verify_live_connection(self) -> dict[str, Any]:
        """Xác minh kết nối thực tế bằng 1 yêu cầu ngắn (phân biệt rõ 200 / 401 / 403 / 429 / 502)."""
        try:
            from connectors.gemini_web.server import start_background_server

            if not start_background_server(wait_ready_sec=3.0):
                return {"ok": False, "code": "bridge_offline", "http_status": 502, "message": "Mất kết nối Web Bridge (127.0.0.1:2052)."}
        except Exception:
            pass
        try:
            with httpx.Client(timeout=55.0) as cli:
                r = cli.post(f"{self._base_url()}/api/verify", json={})
                if r.status_code == 200:
                    return r.json()
                return {"ok": False, "code": "bridge_offline", "http_status": r.status_code, "message": f"Web Bridge lỗi HTTP {r.status_code}"}
        except Exception as exc:
            return {"ok": False, "code": "bridge_offline", "http_status": 502, "message": f"Mất kết nối Web Bridge: {exc}"}

    def list_models(self, *, live_probe: bool = False) -> list[ModelInfo]:
        if live_probe:
            try:
                with httpx.Client(timeout=0.35) as cli:
                    r = cli.get(f"{self._base_url()}/api/models")
                    if r.status_code == 200:
                        items = r.json().get("models") or []
                        if items:
                            return [
                                ModelInfo(
                                    id=str(m.get("id", "gemini-web-active")),
                                    name=str(m.get("name", "Model đang chọn trên Google AI Studio")),
                                    description=str(m.get("description", "")),
                                )
                                for m in items
                            ]
            except Exception:
                pass
        return [
            ModelInfo(
                id="gemini-web-active",
                name="Gemini Web (gemini.google.com)",
                description="Dùng trực tiếp trang Gemini Web (gemini.google.com) với tài khoản Google đã đăng nhập.",
            )
        ]

    def call_raw(self, prompt: str, model: str = "") -> str:
        """Gửi trực tiếp prompt thô (không bọc prompt dịch phụ đề) tới Gemini Web Bridge — dùng cho Review Phim AI."""
        from connectors.gemini_web.server import start_background_server

        if not start_background_server(wait_ready_sec=4.0):
            raise TranslateTemporaryError("Mất kết nối Web Bridge.", http_status=502)

        t_sec = self._timeout_sec()
        payload: dict[str, Any] = {
            "model": model or "gemini-web-active",
            "messages": [{"role": "user", "content": prompt}],
            "timeout_sec": t_sec,
        }
        try:
            with httpx.Client(timeout=t_sec + 20.0) as cli:
                resp = cli.post(f"{self._base_url()}/v1/chat/completions", json=payload)
        except httpx.TimeoutException as exc:
            raise TranslateTemporaryError(f"Quá thời gian chờ phản hồi ({int(t_sec)} giây).", http_status=504) from exc
        except httpx.HTTPError as exc:
            raise TranslateTemporaryError(f"Mất kết nối Web Bridge: {exc}", http_status=502) from exc

        if resp.status_code >= 400:
            try:
                detail = str(resp.json().get("detail", resp.text))
            except Exception:
                detail = resp.text
            low = detail.lower()
            if resp.status_code == 401:
                raise TranslateAuthError(detail)
            if resp.status_code == 403 or "permission denied" in low or "account permissions" in low:
                raise TranslatePermissionError(detail)
            if resp.status_code == 429 or "quota" in low or "rate limit" in low:
                retry_after = float(resp.headers.get("Retry-After", "15") or 15)
                raise TranslateRateLimitError(detail, retry_after_sec=retry_after)
            raise TranslateTemporaryError(f"Gemini Web Bridge lỗi HTTP {resp.status_code}: {detail}", http_status=resp.status_code)

        data = resp.json()
        return str(data["choices"][0]["message"]["content"] or "").strip()

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        if not segments:
            return []

        prompt = self._build_batch_prompt(segments, context, glossary)
        raw_content = self.call_raw(prompt, model=context.model or "gemini-web-active")
        return self._parse_batch_response(raw_content, len(segments))

    @staticmethod
    def _build_batch_prompt(
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> str:
        target_lang = getattr(context, "target_lang", "vi") or "vi"
        lang_label = "Tiếng Việt" if target_lang.lower().startswith("vi") else target_lang
        lines: list[str] = [
            f"Bạn là biên dịch viên phụ đề & lồng tiếng phim chuyên nghiệp. Hãy dịch {len(segments)} dòng thoại sau sang {lang_label}.",
            "YÊU CẦU CHẤT LƯỢNG & KHỚP THỜI LƯỢNG BẮT BUỘC:\n"
            "1. PHÂN TÍCH NHÂN VẬT & VAI VẾ: Đọc toàn bộ các dòng thoại để xác định mối quan hệ nhân vật (bạn thân, vợ chồng, ông cháu, cấp trên/cấp dưới, người lớn/trẻ nhỏ...) và chọn cách XƯNG HÔ tiếng Việt chuẩn xác, nhất quán xuyên suốt.\n"
            "2. KHỚP THỜI LƯỢNG LỒNG TIẾNG & PHỤ ĐỀ: Mỗi dòng có thẻ thời lượng & giới hạn từ dạng `[1.2s · ≤5 từ]`. PHẢI dịch súc tích, khẩu ngữ tự nhiên, số từ tiếng Việt ≤ giới hạn từ của dòng đó để giọng lồng tiếng tốc độ 1.0x khớp chặt khung hình & phụ đề, không bị nói vội hay tràn sang câu sau.\n"
            "3. SÁT NGHĨA & TỰ HIỆU ĐÍNH ASR: Giữ đúng ý gốc, sắc thái cảm xúc; nếu nhận diện thấy lỗi ASR sai chữ đồng âm (tên riêng, họ tộc, từ lóng), tự hiệu đính theo đúng ngữ cảnh câu chuyện.\n"
            "4. TUYỆT ĐỐI KHÔNG chép lại thẻ `[...s · ≤... từ]` vào bản dịch.",
            f"QUY TẮC ĐỊNH DẠNG BẮT BUỘC: Chỉ trả về ĐÚNG {len(segments)} dòng theo định dạng `1| <bản dịch>`, `2| <bản dịch>`, ..., `{len(segments)}| <bản dịch>`. KHÔNG in phần phân tích, KHÔNG gộp dòng, KHÔNG thêm lời mở đầu/kết thúc, KHÔNG bọc markdown.",
        ]
        if glossary:
            g_str = "; ".join(f"{g.source_term} -> {g.target_term}" for g in glossary[:40])
            lines.append(f"Từ điển bắt buộc: {g_str}")
        if context.pronouns:
            p_str = "; ".join(
                f"{p.speaker} gọi {p.listener}: {p.self_pronoun}/{p.other_pronoun}"
                for p in context.pronouns[:25]
            )
            lines.append(f"Bảng xưng hô: {p_str}")
        if context.before_segments:
            before_txt = "\n".join(s.translated_text or s.source_text for s in context.before_segments[-3:])
            lines.append("Ngữ cảnh trước (chỉ tham khảo, KHÔNG dịch lại):\n" + before_txt)
        if context.after_segments:
            after_txt = "\n".join(s.source_text for s in context.after_segments[:3])
            lines.append("Ngữ cảnh sau (chỉ tham khảo, KHÔNG dịch lại):\n" + after_txt)

        numbered_rows: list[str] = []
        for i, s in enumerate(segments, start=1):
            dur_s = max(0.3, (s.end_ms - s.start_ms) / 1000.0) if s.end_ms > s.start_ms else 1.8
            next_gap_s = 0.0
            if i < len(segments) and segments[i].start_ms > s.end_ms:
                next_gap_s = min(0.30, ((segments[i].start_ms - s.end_ms) / 1000.0) * 0.4)
            budget_s = dur_s + next_gap_s
            max_words = max(2, int(round(budget_s * 3.9)))
            src_clean = s.source_text.replace("\n", " ").strip()
            numbered_rows.append(f"{i}| [{dur_s:.1f}s · ≤{max_words} từ] {src_clean}")
        lines.append("Danh sách cần dịch:\n" + "\n".join(numbered_rows))
        return "\n\n".join(lines)

    @staticmethod
    def _parse_batch_response(raw: str, expected: int) -> list[str]:
        txt = (raw or "").strip()
        # Gỡ thẻ thinking/reasoning nếu có
        txt = re.sub(r"<think>[\s\S]*?</think>", "", txt, flags=re.IGNORECASE).strip()

        # 1. Ưu tiên định dạng đánh số chuẩn `1| ...` / `**1|** ...` / `[1] ...` .. `N| ...`
        by_num: dict[int, str] = {}
        chunks = txt.splitlines()
        if len(chunks) < expected and ("|" in txt or "｜" in txt):
            chunks = re.split(r"(?=(?:^|\s)\*{0,2}\[?\d+\]?\*{0,2}\s*[\|｜])", txt)
        for ln in chunks:
            clean_ln = re.sub(r"^\s*[-*•]\s+", "", ln).strip()
            clean_ln = re.sub(r"^\*{1,2}(\d+\s*[\|｜\.\):]?)\*{1,2}", r"\1", clean_ln)
            m = re.match(r"^\s*\[?(\d+)\]?\s*[\|｜]\s*(.*)$", clean_ln)
            if m:
                idx = int(m.group(1))
                if 1 <= idx <= expected:
                    val = m.group(2).strip().strip("`")
                    val = re.sub(r"^\[\s*[\d.]+s\s*[·•-]\s*≤?\d+\s*từ\s*\]\s*", "", val, flags=re.IGNORECASE).strip()
                    by_num[idx] = val
        if len(by_num) == expected:
            return [by_num[i] for i in range(1, expected + 1)]

        # 2. Hỗ trợ JSON: {"translations": [...]}, mảng [...], mảng object [{"id": 1, "text": ...}], hoặc {"1": "..."}
        fence = re.search(r"```(?:json)?\s*([\[\{][\s\S]*?[\]\}])\s*```", txt, flags=re.IGNORECASE)
        json_cand = fence.group(1).strip() if fence else txt
        if not fence:
            m_obj = re.search(r"\{[\s\S]*\}", txt)
            m_arr = re.search(r"\[[\s\S]*\]", txt)
            if m_obj and (not m_arr or m_obj.start() < m_arr.start()):
                json_cand = m_obj.group(0).strip()
            elif m_arr:
                json_cand = m_arr.group(0).strip()
        try:
            parsed = json.loads(json_cand)
            if isinstance(parsed, dict) and isinstance(parsed.get("translations"), list):
                parsed = parsed["translations"]
            if isinstance(parsed, list) and len(parsed) == expected:
                out_list: list[str] = []
                for item in parsed:
                    if isinstance(item, dict):
                        val = item.get("text") or item.get("translation") or item.get("translated") or item.get("vi") or ""
                        out_list.append(str(val).strip())
                    else:
                        out_list.append(str(item).strip())
                if len(out_list) == expected:
                    return out_list
            if isinstance(parsed, dict) and len(parsed) >= expected:
                ordered = [str(parsed.get(str(i), "")).strip() for i in range(1, expected + 1)]
                if all(ordered):
                    return ordered
        except Exception:
            pass

        # 3. Dự phòng: tách theo dòng đánh số `[1] ...`, `(1) ...`, `1. ...`, `1) ...`, `1: ...`
        by_dot: dict[int, str] = {}
        for ln in txt.splitlines():
            clean_ln = re.sub(r"^\s*[-*•]\s+", "", ln).strip()
            clean_ln = re.sub(r"^\*{1,2}(\d+\s*[\|｜\.\):]?)\*{1,2}", r"\1", clean_ln)
            m = re.match(r"^\s*[\[\(]?(\d+)[\]\)]?\s*[\.\)\-:\|｜]?\s+(.+)$", clean_ln)
            if m:
                idx = int(m.group(1))
                if 1 <= idx <= expected:
                    by_dot[idx] = m.group(2).strip()
        if len(by_dot) == expected:
            return [by_dot[i] for i in range(1, expected + 1)]

        # 4. Lọc bỏ các dòng nhãn thừa / lời dẫn mở đầu phổ biến của AI
        _chatter_prefix = (
            "dưới đây là",
            "bản dịch",
            "here is the translation",
            "here are the translations",
            "translation:",
            "kết quả dịch",
        )
        clean_lines = []
        for ln in txt.splitlines():
            s = ln.strip()
            low = s.lower()
            if not s or low in {"json", "```", "```json", "text", "```text"} or s.startswith("```"):
                continue
            if any(low.startswith(p) for p in _chatter_prefix) and s.endswith(":"):
                continue
            s = re.sub(r"^\s*[\[\(]?\d+[\]\)]?\s*[\|｜\.\)\-:]\s*", "", s).strip()
            if s:
                clean_lines.append(s)
        if len(clean_lines) == expected:
            return clean_lines
        if expected == 1 and clean_lines:
            return [" ".join(clean_lines)]
        return clean_lines
