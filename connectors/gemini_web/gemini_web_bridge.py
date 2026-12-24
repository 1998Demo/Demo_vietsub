from __future__ import annotations

import asyncio
import base64
import logging
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from connectors.gemini_web.browser_session import GEMINI_WEB_URL, GoogleBrowserSession

logger = logging.getLogger(__name__)


class GeminiBridgeError(RuntimeError):
    """Lỗi kết nối/tạm thời từ cầu nối Google AI Studio (HTTP 502/503)."""


class GoogleSessionExpiredError(GeminiBridgeError):
    """Phiên đăng nhập Google đã hết hạn hoặc bị đăng xuất (HTTP 401)."""


class GeminiPermissionDeniedError(GeminiBridgeError):
    """Tài khoản Google / Project / Model không có quyền truy cập (HTTP 403 — KHÔNG retry)."""


class GeminiRateLimitError(GeminiBridgeError):
    """Đạt giới hạn tần suất / hạn mức Google AI Studio (HTTP 429)."""

    def __init__(self, message: str, retry_after_sec: float = 15.0) -> None:
        super().__init__(message)
        self.retry_after_sec = float(retry_after_sec)


class GeminiTimeoutError(GeminiBridgeError):
    """Quá thời gian chờ phản hồi từ Gemini trên Google AI Studio (HTTP 504)."""


_UI_NOISE_PATTERNS = (
    re.compile(r"^\s*(Model|Gemini|Thought for \d+.*|Thinking Process:?)\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\n?\s*(content_copy|thumb_up|thumb_down|edit|more_vert|refresh|volume_up|share|Copy|Edit|Rerun)\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\n?\s*\d{1,2}:\d{2}\s*(?:AM|PM)?\s*[·•]\s*[\d.]+s\s*$", re.IGNORECASE | re.MULTILINE),
)

_PERM_PAT = re.compile(r"permission denied|check your account permissions|project settings|caller does not have permission", re.IGNORECASE)
_RATE_PAT = re.compile(r"quota exceeded|resource has been exhausted|rate limit|too many requests|429", re.IGNORECASE)
_TEMP_PAT = re.compile(r"an internal error has occurred|model is overloaded|service unavailable|bad gateway", re.IGNORECASE)


def classify_ai_studio_error(text: str) -> GeminiBridgeError | None:
    """Phân loại chính xác lỗi trả về trong khung chat Google AI Studio (403 / 429 / 503)."""
    sample = (text or "").strip()
    if len(sample) > 500:
        return None
    if _PERM_PAT.search(sample):
        return GeminiPermissionDeniedError(
            "Google AI Studio báo lỗi 'Permission denied' (HTTP 403) — tài khoản Google, Google Cloud Project hoặc model đang chọn chưa có quyền sử dụng.\n"
            "Cách xử lý: Bấm 'Gemini Web' → 'Mở cửa sổ đăng nhập Google AI Studio', chọn model miễn phí hợp lệ (vd: Gemini 2.5 Flash) "
            "và kiểm tra/chọn lại Project trên tài khoản Google của bạn.\n"
            f"(Phản hồi gốc: {sample})"
        )
    if _RATE_PAT.search(sample):
        return GeminiRateLimitError(
            f"Google AI Studio đạt giới hạn yêu cầu (HTTP 429). Vui lòng chờ rồi tiếp tục.\n(Phản hồi gốc: {sample})",
            retry_after_sec=15.0,
        )
    if _TEMP_PAT.search(sample):
        return GeminiBridgeError(f"Máy chủ Google AI Studio gặp lỗi tạm thời (HTTP 503): {sample}")
    return None


def detect_ai_studio_error(text: str) -> str | None:
    err = classify_ai_studio_error(text)
    return str(err) if err is not None else None


def clean_gemini_response(raw_text: str) -> str:
    """Làm sạch nội dung phản hồi lấy từ DOM Google AI Studio (bỏ nút copy/metadata thừa)."""
    text = (raw_text or "").replace("\r\n", "\n").strip()
    for pat in _UI_NOISE_PATTERNS:
        text = pat.sub("", text)
    # Bỏ các dòng trống thừa đầu/cuối
    return text.strip()


def decode_image_data_url(data_url: str, tmp_dir: Path) -> Path:
    """Giải mã ảnh base64 (`data:image/png;base64,...`) hoặc đường dẫn file cục bộ sang tệp ảnh để upload."""
    raw = (data_url or "").strip()
    if raw.startswith("data:"):
        m = re.match(r"^data:image/([a-zA-Z0-9.+-]+);base64,(.+)$", raw, flags=re.DOTALL)
        if not m:
            raise GeminiBridgeError("Định dạng image_url base64 không hợp lệ.")
        ext = m.group(1).lower().replace("jpeg", "jpg")
        b64 = m.group(2)
        payload = base64.b64decode(b64)
        out = tmp_dir / f"upload_{int(time.time() * 1000)}_{len(payload)}.{ext}"
        out.write_bytes(payload)
        return out
    p = Path(raw)
    if p.is_file():
        return p
    raise GeminiBridgeError(f"Không hỗ trợ nguồn ảnh (chỉ hỗ trợ base64 data URL hoặc file cục bộ): {raw[:60]}")


def extract_prompt_and_images_from_messages(messages: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """Chuyển mảng OpenAI `messages` (text + image_url) thành (prompt_text, list_image_urls)."""
    parts: list[str] = []
    images: list[str] = []
    for msg in messages:
        role = str(msg.get("role", "user")).strip().lower()
        content = msg.get("content", "")
        text_chunks: list[str] = []
        if isinstance(content, str):
            if content.strip():
                text_chunks.append(content.strip())
        elif isinstance(content, list):
            for item in content:
                if not isinstance(item, dict):
                    continue
                itype = item.get("type", "")
                if itype == "text" and item.get("text"):
                    text_chunks.append(str(item["text"]).strip())
                elif itype == "image_url":
                    img_obj = item.get("image_url")
                    url = img_obj.get("url", "") if isinstance(img_obj, dict) else str(img_obj or "")
                    if url:
                        images.append(url)
        if text_chunks:
            joined = "\n".join(text_chunks)
            if role == "system":
                parts.append(f"[Hướng dẫn hệ thống]\n{joined}")
            elif role == "assistant":
                parts.append(f"[Trả lời trước]\n{joined}")
            else:
                parts.append(joined)
    return "\n\n".join(parts).strip(), images


class GeminiWebBridge:
    """Bộ gửi prompt (văn bản / ảnh) & trích xuất kết quả sạch từ Google AI Studio.

    - Dùng `asyncio.Lock` tuần tự hóa mọi yêu cầu để tránh nhiều request ghi đè cùng 1 tab.
    - Chờ nút Stop biến mất và khối phản hồi ngừng thay đổi trong `stable_sec` (mặc định 1.5s).
    - Timeout mặc định 90 giây và báo lỗi rõ ràng nếu phiên Google bị đăng xuất.
    """

    def __init__(
        self,
        session: GoogleBrowserSession,
        timeout_sec: float = 120.0,
        stable_sec: float = 1.5,
    ) -> None:
        self.session = session
        self.timeout_sec = float(timeout_sec)
        self.stable_sec = float(min(stable_sec, 1.0))
        self._lock = asyncio.Lock()
        self._last_model_file = self.session.profile_dir.parent / "gemini_web_last_model.json"
        self._verified_ready: bool = False

    def get_last_working_model(self) -> str:
        try:
            if self._last_model_file.is_file():
                import json

                return str(json.loads(self._last_model_file.read_text(encoding="utf-8")).get("model_name", "")).strip()
        except Exception:
            pass
        return ""

    def _save_last_working_model(self, model_name: str) -> None:
        if not model_name.strip():
            return
        try:
            import json

            self._last_model_file.parent.mkdir(parents=True, exist_ok=True)
            self._last_model_file.write_text(
                json.dumps({"model_name": model_name.strip(), "updated_at": time.time()}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass

    async def detect_active_model_name(self, page: Any) -> str:
        """Đọc tên model thực tế đang chọn trên giao diện Gemini Web (gemini.google.com)."""
        js = """
        () => {
            const sels = [
                'bard-mode-switcher button',
                '[data-test-id="bard-mode-menu-button"]',
                'button[aria-label*="mode" i]',
                'button[aria-label*="model" i]',
                '.logo-pill-label-container',
                '.mode-switcher-label'
            ];
            for (const s of sels) {
                const el = document.querySelector(s);
                if (el) {
                    const t = (el.innerText || el.textContent || '').trim().split('\\n')[0].trim();
                    if (t && t.length >= 2 && t.length <= 80) return t;
                }
            }
            return 'Gemini Web';
        }
        """
        try:
            return str(await page.evaluate(js) or "").strip()
        except Exception:
            return "Gemini Web"

    async def list_live_models(self) -> list[dict[str, str]]:
        """Lấy model thực tế đang chọn trên Gemini Web + model hoạt động gần nhất."""
        models: list[dict[str, str]] = []
        active_name = ""
        if self.session.is_running and not self.session.is_busy:
            active_name = await self.detect_active_model_name(self.session._page)
        last_ok = self.get_last_working_model()
        label = active_name or last_ok or "Gemini (gemini.google.com)"
        models.append(
            {
                "id": "gemini-web-active",
                "name": f"{label} (Gemini Web)",
                "description": "Sử dụng trực tiếp trang Gemini Web (gemini.google.com) với tài khoản Google đã đăng nhập.",
            }
        )
        return models

    async def verify_connection(self, timeout_sec: float = 45.0) -> dict[str, Any]:
        """Kiểm tra thực tế: phiên đăng nhập + khả năng gửi 1 yêu cầu ngắn (xác minh quyền model/Project)."""
        try:
            ans = await self.send_prompt("Chỉ trả về đúng 2 chữ: OK", timeout_sec=timeout_sec)
            self._verified_ready = True
            active_model = ""
            if self.session.is_running:
                active_model = await self.detect_active_model_name(self.session._page)
            if active_model:
                self._save_last_working_model(active_model)
            return {
                "ok": True,
                "code": "ready",
                "http_status": 200,
                "model": active_model or self.get_last_working_model(),
                "message": "Đã kết nối – Sẵn sàng dịch.",
                "sample": ans[:60],
            }
        except GoogleSessionExpiredError as exc:
            self._verified_ready = False
            return {"ok": False, "code": "logged_out", "http_status": 401, "message": str(exc)}
        except GeminiPermissionDeniedError as exc:
            self._verified_ready = False
            return {"ok": False, "code": "permission_denied", "http_status": 403, "message": str(exc)}
        except GeminiRateLimitError as exc:
            self._verified_ready = False
            return {"ok": False, "code": "rate_limited", "http_status": 429, "message": str(exc), "retry_after_sec": exc.retry_after_sec}
        except GeminiTimeoutError as exc:
            self._verified_ready = False
            return {"ok": False, "code": "timeout", "http_status": 504, "message": str(exc)}
        except Exception as exc:
            self._verified_ready = False
            return {"ok": False, "code": "bridge_error", "http_status": 502, "message": str(exc)}

    async def send_prompt(
        self,
        prompt: str,
        image_urls: list[str] | None = None,
        timeout_sec: float | None = None,
    ) -> str:
        """Gửi prompt (kèm ảnh nếu có) lên AI Studio và trả về câu trả lời cuối cùng đã làm sạch."""
        if not prompt.strip() and not image_urls:
            raise GeminiBridgeError("Nội dung prompt và ảnh đều đang trống.")

        eff_timeout = float(timeout_sec or self.timeout_sec)
        async with self._lock:
            self.session.set_busy(True)
            temp_files: list[Path] = []
            try:
                # Chạy ẩn hoàn toàn dưới nền khi dịch (không bật cửa sổ Chrome đè màn hình)
                page = await self.session.ensure_browser(headless=True)

                # a) Mở trang chat mới trên Gemini (gemini.google.com/app)
                await page.goto(GEMINI_WEB_URL, wait_until="domcontentloaded", timeout=45_000)

                # Chờ giao diện Gemini Web tải xong & hiện ô nhập prompt (tối đa 25s)
                prompt_box = await self._wait_for_prompt_box(page, wait_sec=25.0)
                self.session._save_login_flag(True, str(page.url or ""))

                # Đếm số khối phản hồi model hiện có trước khi gửi
                prev_turns = await self._count_model_turns(page)

                # b) Nếu có ảnh đính kèm: tải lên ô nhập liệu input[type="file"]
                if image_urls:
                    tmp_dir = Path(tempfile.mkdtemp(prefix="hvsub_gemini_img_"))
                    upload_paths: list[str] = []
                    for u in image_urls:
                        fp = decode_image_data_url(u, tmp_dir)
                        if fp.parent == tmp_dir:
                            temp_files.append(fp)
                        upload_paths.append(str(fp))
                    await self._upload_images(page, upload_paths)

                # c) Nhập prompt dịch vào ô nhập liệu
                await self._fill_prompt(page, prompt, target=prompt_box)

                # d) Bấm nút Run / nhấn Ctrl+Enter
                await self._trigger_run(page)

                # Chờ nút Stop biến mất và khối phản hồi ngừng thay đổi trong 2.0s
                answer = await self._wait_for_stable_response(page, prev_turns, eff_timeout)
                cleaned = clean_gemini_response(answer)
                if not cleaned:
                    raise GeminiBridgeError("Gemini trả về nội dung trống.")
                err_exc = classify_ai_studio_error(cleaned)
                if err_exc is not None:
                    self._verified_ready = False
                    raise err_exc
                self._verified_ready = True
                active_model = await self.detect_active_model_name(page)
                if active_model:
                    self._save_last_working_model(active_model)
                return cleaned
            finally:
                self.session.set_busy(False)
                for fp in temp_files:
                    try:
                        fp.unlink(missing_ok=True)
                    except Exception:
                        pass

    async def _upload_images(self, page: Any, file_paths: list[str]) -> None:
        file_input = page.locator('input[type="file"]').first
        if await file_input.count() == 0:
            # Một số phiên bản UI AI Studio cần bấm nút "+" / "Insert" để mount input[type="file"]
            add_btn = page.locator(
                'button[aria-label*="Insert"], button[aria-label*="Add"], button[aria-label*="Upload"], button:has-text("add_circle")'
            ).first
            if await add_btn.count() > 0:
                try:
                    await add_btn.click(timeout=3000)
                    await asyncio.sleep(0.4)
                except Exception:
                    pass
        if await file_input.count() == 0:
            raise GeminiBridgeError("Không tìm thấy ô tải ảnh (input[type='file']) trên Google AI Studio.")
        await file_input.set_input_files(file_paths)
        await asyncio.sleep(1.2)

    async def _wait_for_prompt_box(self, page: Any, wait_sec: float = 25.0) -> Any:
        """Chờ giao diện Gemini Web (gemini.google.com) render xong và trả về locator ô nhập prompt hiển thị."""
        selectors = [
            'rich-textarea div.ql-editor[contenteditable="true"]',
            'div.ql-editor[contenteditable="true"]',
            'rich-textarea [contenteditable="true"]',
            'div[contenteditable="true"][role="textbox"]',
            'textarea[aria-label*="prompt" i]',
            'textarea',
            '[contenteditable="true"]',
            '[role="textbox"]',
        ]
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            url = str(page.url or "").lower()
            if "accounts.google.com" in url or "/signin" in url or "servicelogin" in url:
                self.session._save_login_flag(False, url)
                raise GoogleSessionExpiredError(
                    "Phiên đăng nhập Gemini (gemini.google.com) đã hết hạn hoặc chưa đăng nhập. "
                    "Vui lòng bấm 'Gemini Web' để đăng nhập lại."
                )

            for sel in selectors:
                loc = page.locator(sel)
                try:
                    cnt = await loc.count()
                    for i in range(cnt):
                        cand = loc.nth(i)
                        if await cand.is_visible():
                            box = await cand.bounding_box()
                            if box and box.get("width", 0) >= 120 and box.get("height", 0) >= 18:
                                return cand
                except Exception:
                    continue

            await asyncio.sleep(0.35)

        raise GeminiBridgeError(
            "Không tìm thấy ô nhập prompt trên Gemini (gemini.google.com) sau 25 giây "
            f"(URL hiện tại: {page.url}). Hãy mở cửa sổ 'Gemini Web' kiểm tra xem bạn đã đăng nhập xong chưa."
        )

    async def _dismiss_overlays(self, page: Any) -> None:
        """Đóng các popup/overlay Material (cdk-overlay-backdrop) nếu đang che khung nhập trên Gemini Web."""
        try:
            has_backdrop = await page.locator(".cdk-overlay-backdrop.cdk-overlay-backdrop-showing").count()
            if has_backdrop > 0:
                await page.keyboard.press("Escape")
                await asyncio.sleep(0.25)
                if await page.locator(".cdk-overlay-backdrop.cdk-overlay-backdrop-showing").count() > 0:
                    await page.locator(".cdk-overlay-backdrop.cdk-overlay-backdrop-showing").first.click(force=True)
                    await asyncio.sleep(0.25)
        except Exception:
            pass

    async def _fill_prompt(self, page: Any, prompt: str, target: Any = None) -> None:
        if target is None:
            target = await self._wait_for_prompt_box(page, wait_sec=15.0)
        await self._dismiss_overlays(page)
        try:
            await target.click(timeout=4000)
        except Exception:
            await self._dismiss_overlays(page)
            await target.click(force=True, timeout=4000)
        await asyncio.sleep(0.1)
        # Điền toàn bộ văn bản nhiều dòng bằng execCommand('insertText') để không gửi sớm khi có ký tự xuống dòng
        filled = False
        try:
            await target.evaluate(
                """(el, text) => {
                    el.focus();
                    const sel = window.getSelection();
                    const range = document.createRange();
                    range.selectNodeContents(el);
                    sel.removeAllRanges();
                    sel.addRange(range);
                    document.execCommand('insertText', false, text);
                    el.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertText', data: text }));
                }""",
                prompt,
            )
            cur = str(await target.inner_text() or "").strip()
            filled = len(cur) > 0
        except Exception:
            filled = False
        if not filled:
            try:
                await target.fill(prompt)
            except Exception:
                await page.keyboard.insert_text(prompt)
        await asyncio.sleep(0.25)

    async def _trigger_run(self, page: Any) -> None:
        await self._dismiss_overlays(page)
        send_selectors = [
            'button[aria-label="Gửi tin nhắn"]',
            'button[aria-label="Send message"]',
            'button[aria-label*="Send" i]',
            'button[aria-label*="Gửi" i]',
            'button.send-button',
            'button[data-test-id="send-button"]',
            '.send-button-container button',
        ]
        for sel in send_selectors:
            btn = page.locator(sel).first
            if await btn.count() > 0 and await btn.is_visible():
                try:
                    if not await btn.is_disabled():
                        await btn.click(timeout=4000)
                        return
                except Exception:
                    pass
        await page.keyboard.press("Enter")

    async def _count_model_turns(self, page: Any) -> int:
        for sel in (
            'model-response message-content',
            'model-response',
            'message-content',
            '.model-response-text',
        ):
            cnt = await page.locator(sel).count()
            if cnt > 0:
                return int(cnt)
        return 0

    async def _is_generating(self, page: Any) -> bool:
        js = """
        () => {
            const stopBtns = document.querySelectorAll(
                'button[aria-label*="Stop" i], button[aria-label*="Dừng" i], button.stop-button'
            );
            for (const el of stopBtns) {
                if (el.disabled) continue;
                const rect = el.getBoundingClientRect();
                if (rect.width > 0 && rect.height > 0) return true;
            }
            return false;
        }
        """
        try:
            return bool(await page.evaluate(js))
        except Exception:
            return False

    async def _extract_latest_model_text(self, page: Any) -> str:
        """Trích xuất TOÀN BỘ nội dung khối trả lời cuối cùng của Gemini Web, giữ nguyên 100% dấu xuống dòng."""
        js = """
        () => {
            const NOISE_SEL = [
                'button', 'mat-icon', '.response-footer', '.actions-container',
                'model-thoughts', '.thought-container', 'mat-expansion-panel',
                '.code-block-header', '.author-label', '.role-label',
                '.feedback-container', '.tts-button', 'message-actions'
            ].join(',');
            const BLOCK_TAGS = new Set([
                'P', 'DIV', 'LI', 'BR', 'TR', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6',
                'PRE', 'BLOCKQUOTE', 'SECTION', 'ARTICLE'
            ]);

            function collectText(node) {
                if (!node) return '';
                if (node.nodeType === Node.TEXT_NODE) {
                    return node.nodeValue || '';
                }
                if (node.nodeType !== Node.ELEMENT_NODE) return '';
                if (node.matches && node.matches(NOISE_SEL)) return '';
                const tag = node.tagName;
                if (tag === 'PRE' || tag === 'CODE') {
                    return (node.textContent || '') + (tag === 'PRE' ? '\\n' : '');
                }
                if (tag === 'BR') return '\\n';
                let out = '';
                for (const ch of node.childNodes) {
                    out += collectText(ch);
                }
                if (BLOCK_TAGS.has(tag)) {
                    out += '\\n';
                }
                return out;
            }

            const turnSelectors = [
                'model-response message-content .markdown',
                'model-response message-content',
                'model-response .model-response-text',
                'model-response',
                'message-content'
            ];
            for (const sel of turnSelectors) {
                const turns = Array.from(document.querySelectorAll(sel));
                if (turns.length > 0) {
                    const last = turns[turns.length - 1];
                    const raw = collectText(last)
                        .replace(/\\r\\n/g, '\\n')
                        .replace(/\\n{3,}/g, '\\n\\n')
                        .trim();
                    if (raw) return raw;
                }
            }
            return '';
        }
        """
        try:
            res = await page.evaluate(js)
            return str(res or "")
        except Exception:
            return ""

    async def _wait_for_stable_response(self, page: Any, prev_turns: int, timeout_sec: float) -> str:
        deadline = time.monotonic() + timeout_sec
        last_text = ""
        last_change_at = time.monotonic()
        saw_response = False

        while time.monotonic() < deadline:
            url = str(page.url or "").lower()
            if "accounts.google.com" in url:
                self.session._save_login_flag(False, url)
                raise GoogleSessionExpiredError("Phiên Google đã bị đăng xuất trong lúc chờ phản hồi.")

            generating = await self._is_generating(page)
            cur_turns = await self._count_model_turns(page)
            cur_text = await self._extract_latest_model_text(page)
            clean_probe = clean_gemini_response(cur_text)

            is_placeholder = clean_probe.lower() in {"", "model", "gemini", "thinking", "thinking...", "..."}
            if cur_turns > prev_turns and not is_placeholder:
                saw_response = True

            if cur_text != last_text:
                last_text = cur_text
                last_change_at = time.monotonic()

            # Khi nút Stop đã biến mất, đã có phản hồi thật và nội dung ngừng đổi >= 1.0s -> hoàn tất
            if saw_response and not generating and not is_placeholder:
                if (time.monotonic() - last_change_at) >= max(self.stable_sec, 1.0):
                    return last_text

            await asyncio.sleep(0.3)

        if last_text.strip():
            return last_text
        raise GeminiTimeoutError(f"Quá thời gian chờ phản hồi từ Google AI Studio ({int(timeout_sec)} giây).")
