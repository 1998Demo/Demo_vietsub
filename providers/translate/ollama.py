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
from core.provider_setup import ensure_ollama_running
from providers.translate.base import TranslateProvider
from providers.translate.prompt_utils import (
    build_translation_system_prompt,
    build_translation_user_prompt,
    parse_translations_json,
)


class OllamaTranslateProvider(TranslateProvider):
    """Adapter Ollama cục bộ chính thức (/api/tags & /api/chat).

    - Không hardcode model: đọc danh sách model đã cài từ GET /api/tags.
    - Đánh dấu rõ các model 3B–7B Q4_K_M phù hợp máy đích RTX 3050 (4 GB VRAM).
    - Tuân thủ GPUManager: giải phóng model TTS local khác trên GPU trước khi chạy Ollama trên GPU,
      và truyền num_gpu=0 khi người dùng chọn chế độ CPU.
    """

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

    @property
    def base_url(self) -> str:
        raw = str(self.spec.default_options.get("base_url", "http://127.0.0.1:11434"))
        return raw.rstrip("/")

    def _client_ctx(self) -> tuple[httpx.Client, bool]:
        if self._client is not None:
            return self._client, False
        return httpx.Client(timeout=120.0), True

    @staticmethod
    def _is_rtx3050_friendly(param_size: str, quant: str) -> bool:
        q_ok = "Q4_K_M" in quant.upper() or "Q4_" in quant.upper()
        m = re.search(r"(\d+(?:\.\d+)?)\s*B", param_size.upper())
        if not m:
            return q_ok
        size_b = float(m.group(1))
        return q_ok and (2.5 <= size_b <= 7.5)

    def check_connection(self) -> ConnectionCheckResult:
        t0 = time.perf_counter()
        try:
            try:
                models = self.list_models()
            except httpx.ConnectError:
                # Tự động khởi động dịch vụ Ollama khi gặp WinError 10061 tại cổng 11434
                ok_start, start_msg = ensure_ollama_running(self.base_url, timeout_s=10.0)
                if not ok_start:
                    return ConnectionCheckResult(
                        ok=False,
                        status=ConnectionStatus.DISCONNECTED if "Chưa cài đặt" in start_msg else ConnectionStatus.ERROR,
                        message=start_msg,
                    )
                models = self.list_models()

            latency = round((time.perf_counter() - t0) * 1000, 1)
            if not models:
                return ConnectionCheckResult(
                    ok=True,
                    status=ConnectionStatus.CONNECTED,
                    message="Ollama đang chạy nhưng chưa tải model nào. Khuyến nghị tải model 3B–7B bản Q4_K_M cho RTX 3050 4 GB.",
                    latency_ms=latency,
                )
            return ConnectionCheckResult(
                ok=True,
                status=ConnectionStatus.CONNECTED,
                message=f"Kết nối Ollama thành công ({len(models)} model local, {latency} ms).",
                latency_ms=latency,
            )
        except Exception as exc:
            return ConnectionCheckResult(
                ok=False,
                status=ConnectionStatus.ERROR,
                message=f"Không kết nối được Ollama tại {self.base_url} (hãy đảm bảo Ollama đã cài và đang chạy): {exc}",
            )

    def list_models(self) -> list[ModelInfo]:
        client, should_close = self._client_ctx()
        try:
            resp = client.get(f"{self.base_url}/api/tags")
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        models: list[ModelInfo] = []
        for item in data.get("models", []):
            name = str(item.get("name") or item.get("model") or "")
            if not name:
                continue
            details = item.get("details") or {}
            param_size = str(details.get("parameter_size") or "")
            quant = str(details.get("quantization_level") or "")
            tag_4gb = " [Khuyên dùng 4GB VRAM]" if self._is_rtx3050_friendly(param_size, quant) else ""
            meta = " / ".join(x for x in (param_size, quant) if x)
            display = f"{name} ({meta}){tag_4gb}" if meta else f"{name}{tag_4gb}"
            models.append(ModelInfo(id=name, name=display, description=meta))
        return models

    def translate(
        self,
        segments: list[Segment],
        context: TranslateContext,
        glossary: list[GlossaryEntry],
    ) -> list[str]:
        model_id = context.model.strip()
        if not model_id:
            avail = self.list_models()
            if not avail:
                raise RuntimeError("Ollama chưa có model nào. Vui lòng tải model 3B–7B Q4_K_M trước.")
            model_id = avail[0].id

        compute_mode = "gpu"
        if self.gpu_manager is not None:
            compute_mode = self.gpu_manager.compute_mode
            if compute_mode == "gpu":
                # Đảm bảo chỉ 1 model cục bộ nằm trên GPU 4 GB VRAM tại một thời điểm
                self.gpu_manager.acquire(f"ollama:{model_id}", loader=lambda _dev: model_id)

        sys_prompt = build_translation_system_prompt(context, glossary)
        user_prompt = build_translation_user_prompt(segments, context)

        options: dict[str, Any] = {"temperature": 0.2}
        if compute_mode == "cpu":
            options["num_gpu"] = 0

        body = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "stream": False,
            "format": {
                "type": "object",
                "properties": {
                    "translations": {
                        "type": "array",
                        "items": {"type": "string"},
                    }
                },
                "required": ["translations"],
            },
            "options": options,
            "keep_alive": "5m",
        }

        client, should_close = self._client_ctx()
        try:
            resp = client.post(f"{self.base_url}/api/chat", json=body)
            resp.raise_for_status()
            data = resp.json()
        finally:
            if should_close:
                client.close()

        content = str(data.get("message", {}).get("content", ""))
        return parse_translations_json(content)
