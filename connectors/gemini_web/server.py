from __future__ import annotations

import time
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from connectors.gemini_web.browser_session import GoogleBrowserSession
from connectors.gemini_web.gemini_web_bridge import (
    GeminiBridgeError,
    GeminiPermissionDeniedError,
    GeminiRateLimitError,
    GeminiTimeoutError,
    GeminiWebBridge,
    GoogleSessionExpiredError,
    extract_prompt_and_images_from_messages,
)

HOST = "127.0.0.1"
PORT = 2052

TOS_WARNING_VI = (
    "Lưu ý: Chế độ cầu nối phiên web Google AI Studio hoạt động bằng trình duyệt riêng do bạn tự đăng nhập "
    "(không lưu mật khẩu, không vượt 2FA/CAPTCHA). Việc tự động hóa giao diện web có thể chịu giới hạn "
    "theo Điều khoản dịch vụ của Google; ưu tiên dùng Gemini API chính thức cho sản xuất quy mô lớn."
)


class ChatMessage(BaseModel):
    role: str = "user"
    content: Any


class ChatCompletionRequest(BaseModel):
    model: str = "gemini-web-default"
    messages: list[ChatMessage] = Field(default_factory=list)
    temperature: float | None = None
    max_tokens: int | None = None
    timeout_sec: float | None = 120.0


def create_app(
    session: GoogleBrowserSession | None = None,
    bridge: GeminiWebBridge | None = None,
) -> FastAPI:
    app = FastAPI(title="HVSub Gemini AI Studio Web Bridge", version="1.1.0")
    browser_session = session or GoogleBrowserSession()
    web_bridge = bridge or GeminiWebBridge(browser_session, timeout_sec=120.0, stable_sec=1.5)

    app.state.session = browser_session
    app.state.bridge = web_bridge

    @app.get("/api/status")
    async def api_status() -> dict[str, Any]:
        if browser_session.is_running and not browser_session.is_busy:
            await browser_session.check_logged_in(navigate_if_needed=False)
        st = browser_session.get_status()
        st["verified_ready"] = bool(getattr(web_bridge, "_verified_ready", False))
        st["last_working_model"] = web_bridge.get_last_working_model()
        st["tos_warning"] = TOS_WARNING_VI
        return st

    @app.get("/api/models")
    async def api_models() -> dict[str, Any]:
        models = await web_bridge.list_live_models()
        return {"models": models}

    @app.post("/api/verify")
    async def api_verify() -> dict[str, Any]:
        return await web_bridge.verify_connection(timeout_sec=45.0)

    @app.post("/api/login")
    async def api_login() -> dict[str, Any]:
        try:
            st = await browser_session.open_login_window()
            return {"ok": True, "status": st}
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Không thể mở cửa sổ đăng nhập Google: {exc}") from exc

    @app.post("/api/close")
    async def api_close() -> dict[str, Any]:
        await browser_session.close()
        return {"ok": True, "status": browser_session.get_status()}

    @app.post("/v1/chat/completions")
    async def chat_completions(req: ChatCompletionRequest) -> dict[str, Any]:
        raw_msgs = [m.model_dump() for m in req.messages]
        prompt_text, image_urls = extract_prompt_and_images_from_messages(raw_msgs)
        if not prompt_text and not image_urls:
            raise HTTPException(status_code=400, detail="Thiếu nội dung messages (văn bản hoặc ảnh).")

        try:
            answer = await web_bridge.send_prompt(
                prompt=prompt_text,
                image_urls=image_urls or None,
                timeout_sec=req.timeout_sec or 120.0,
            )
        except GoogleSessionExpiredError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        except GeminiPermissionDeniedError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except GeminiRateLimitError as exc:
            raise HTTPException(
                status_code=429,
                detail=str(exc),
                headers={"Retry-After": str(int(max(1, exc.retry_after_sec)))},
            ) from exc
        except GeminiTimeoutError as exc:
            raise HTTPException(status_code=504, detail=str(exc)) from exc
        except GeminiBridgeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=f"Lỗi xử lý Gemini Web Bridge: {exc}") from exc

        now_ts = int(time.time())
        return {
            "id": f"chatcmpl-{uuid.uuid4().hex[:16]}",
            "object": "chat.completion",
            "created": now_ts,
            "model": req.model or "gemini-web-default",
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": answer,
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": max(1, len(prompt_text) // 4),
                "completion_tokens": max(1, len(answer) // 4),
                "total_tokens": max(2, (len(prompt_text) + len(answer)) // 4),
            },
        }

    return app


app = create_app()

_SERVER_THREAD: "threading.Thread | None" = None
_SERVER_START_LOCK: "threading.Lock | None" = None
_ACTIVE_PORT: int = PORT


def get_active_base_url() -> str:
    return f"http://{HOST}:{_ACTIVE_PORT}"


def _is_our_bridge(host: str, port: int) -> bool:
    try:
        import httpx

        r = httpx.get(f"http://{host}:{port}/api/status", timeout=0.6)
        if r.status_code == 200:
            data = r.json()
            return isinstance(data, dict) and "tos_warning" in data
    except Exception:
        pass
    return False


def start_background_server(host: str = HOST, port: int = PORT, wait_ready_sec: float = 4.0) -> bool:
    """Khởi chạy Local FastAPI server trên luồng nền an toàn cho cả `pythonw.exe` (stdout=None) và Playwright Windows.

    Nếu cổng mặc định (2052) đang bị ứng dụng khác chiếm, tự động chọn cổng trống kế tiếp (2053..2070).
    """
    import asyncio
    import socket
    import sys
    import threading
    import uvicorn

    global _SERVER_THREAD, _SERVER_START_LOCK, _ACTIVE_PORT
    if _SERVER_START_LOCK is None:
        _SERVER_START_LOCK = threading.Lock()

    def _port_open(p: int) -> bool:
        try:
            with socket.create_connection((host, p), timeout=0.3):
                return True
        except OSError:
            return False

    if _is_our_bridge(host, _ACTIVE_PORT):
        return True

    with _SERVER_START_LOCK:
        if _is_our_bridge(host, _ACTIVE_PORT):
            return True

        chosen_port = port
        if _port_open(chosen_port):
            if _is_our_bridge(host, chosen_port):
                _ACTIVE_PORT = chosen_port
                return True
            # Cổng mặc định đang bị ứng dụng khác sử dụng -> tìm cổng trống kế tiếp
            for cand in range(port + 1, port + 20):
                if not _port_open(cand):
                    chosen_port = cand
                    break
        _ACTIVE_PORT = chosen_port

        if _SERVER_THREAD is None or not _SERVER_THREAD.is_alive():
            def _serve(bind_port: int = chosen_port) -> None:
                if sys.platform == "win32":
                    try:
                        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
                    except Exception:
                        pass
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                cfg = uvicorn.Config(
                    app,
                    host=host,
                    port=bind_port,
                    log_config=None,
                    access_log=False,
                )
                srv = uvicorn.Server(cfg)
                # Không gọi signal.signal() trong luồng phụ (sẽ crash ValueError trên Python/Windows)
                srv.install_signal_handlers = lambda: None  # type: ignore[method-assign]
                try:
                    loop.run_until_complete(srv.serve())
                except BaseException:
                    pass
                finally:
                    try:
                        loop.close()
                    except Exception:
                        pass

            _SERVER_THREAD = threading.Thread(target=_serve, name="HVSubGeminiWebServer", daemon=True)
            _SERVER_THREAD.start()

    if wait_ready_sec <= 0.0:
        return _is_our_bridge(host, _ACTIVE_PORT)
    deadline = time.monotonic() + wait_ready_sec
    while time.monotonic() < deadline:
        if _is_our_bridge(host, _ACTIVE_PORT):
            return True
        time.sleep(0.1)
    return _is_our_bridge(host, _ACTIVE_PORT)


def run_server(host: str = HOST, port: int = PORT) -> None:
    import uvicorn

    uvicorn.run(app, host=host, port=port, log_config=None, access_log=False)


if __name__ == "__main__":
    run_server()
