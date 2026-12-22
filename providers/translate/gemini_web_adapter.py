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

    def check_connection(self) -> ConnectionCheckResult:
        try:
            from connectors.gemini_web.server import start_background_server

            start_background_server(wait_ready_sec=1.5)
        except Exception:
            pass
        try:
            with httpx.Client(timeout=3.0) as cli:
                r = cli.get(f"{self._base_url()}/api/status")
                if r.status_code != 200:
                    return ConnectionCheckResult(
                        status=ConnectionStatus.ERROR,
                        message=f"Local API Server (:2052) trả lỗi HTTP {r.status_code}.",
                    )
                st = r.json()
                if st.get("logged_in"):
                    return ConnectionCheckResult(
                        status=ConnectionStatus.CONNECTED,
                        message="Đã đăng nhập Google AI Studio (Phiên Web sẵn sàng).",
                    )
                if st.get("browser_running"):
                    return ConnectionCheckResult(
                        status=ConnectionStatus.DISCONNECTED,
                        message="Đã mở Chrome · Vui lòng hoàn tất đăng nhập Google AI Studio.",
                    )
                return ConnectionCheckResult(
                    status=ConnectionStatus.DISCONNECTED,
                    message="Chưa đăng nhập · Bấm 'Kết nối' để mở cửa sổ đăng nhập Google AI Studio.",
                )
        except Exception:
            return ConnectionCheckResult(
                status=ConnectionStatus.DISCONNECTED,
                message="Local API Server (127.0.0.1:2052) chưa chạy hoặc đang khởi động.",
            )

    def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                id="gemini-web-default",
                name="Gemini AI Studio (Model mặc định trên Web)",
                description="Giữ nguyên model đang chọn trên Google AI Studio (không cần API key).",
            )
        ]

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        if not segments:
            return []

        from connectors.gemini_web.server import start_background_server

        start_background_server(wait_ready_sec=3.0)
        prompt = self._build_batch_prompt(segments, context, glossary)
        payload: dict[str, Any] = {
            "model": context.model or "gemini-web-default",
            "messages": [{"role": "user", "content": prompt}],
            "timeout_sec": 95.0,
        }
        with httpx.Client(timeout=115.0) as cli:
            resp = cli.post(f"{self._base_url()}/v1/chat/completions", json=payload)
            if resp.status_code == 401:
                raise RuntimeError("Phiên đăng nhập Google AI Studio đã hết hạn. Vui lòng bấm 'Kết nối' để đăng nhập lại.")
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("detail", resp.text)
                except Exception:
                    detail = resp.text
                raise RuntimeError(f"Gemini Web Bridge lỗi HTTP {resp.status_code}: {detail}")
            data = resp.json()

        raw_content = str(data["choices"][0]["message"]["content"] or "").strip()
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
            f"Bạn là biên dịch viên phụ đề phim chuyên nghiệp. Hãy dịch các dòng sau sang {lang_label} tự nhiên, mượt mà.",
            f"BẮT BUỘC trả về DUY NHẤT một mảng JSON gồm đúng {len(segments)} chuỗi tương ứng theo đúng thứ tự, không giải thích thêm.",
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
            lines.append("Ngữ cảnh trước:\n" + before_txt)
        if context.after_segments:
            after_txt = "\n".join(s.source_text for s in context.after_segments[:3])
            lines.append("Ngữ cảnh sau:\n" + after_txt)

        src_list = [s.source_text for s in segments]
        lines.append("Danh sách câu cần dịch (JSON):\n" + json.dumps(src_list, ensure_ascii=False))
        return "\n\n".join(lines)

    @staticmethod
    def _parse_batch_response(raw: str, expected: int) -> list[str]:
        txt = raw.strip()
        # Gỡ khối markdown ```json ... ``` nếu Gemini bọc lại
        fence = re.search(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", txt, flags=re.IGNORECASE)
        if fence:
            txt = fence.group(1).strip()
        else:
            m = re.search(r"\[[\s\S]*\]", txt)
            if m:
                txt = m.group(0).strip()

        try:
            arr = json.loads(txt)
            if isinstance(arr, list) and len(arr) == expected:
                return [str(x).strip() for x in arr]
        except Exception:
            pass

        # Dự phòng: tách từng dòng nếu không phải JSON
        fallback = [re.sub(r"^\s*\d+[\.\)\-:]\s*", "", ln).strip() for ln in raw.splitlines() if ln.strip()]
        if len(fallback) == expected:
            return fallback
        if expected == 1 and raw.strip():
            return [raw.strip()]
        return fallback
