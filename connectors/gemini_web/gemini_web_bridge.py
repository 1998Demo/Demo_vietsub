from __future__ import annotations

import asyncio
import base64
import logging
import re
import tempfile
import time
from pathlib import Path
from typing import Any

from connectors.gemini_web.browser_session import AI_STUDIO_NEW_CHAT_URL, GoogleBrowserSession

logger = logging.getLogger(__name__)


class GeminiBridgeError(RuntimeError):
    """Lỗi chung từ cầu nối Google AI Studio."""


class GoogleSessionExpiredError(GeminiBridgeError):
    """Phiên đăng nhập Google đã hết hạn hoặc bị đăng xuất."""


class GeminiTimeoutError(GeminiBridgeError):
    """Quá thời gian chờ phản hồi từ Gemini trên Google AI Studio."""


_UI_NOISE_PATTERNS = (
    re.compile(r"^\s*(Model|Gemini|Thought for \d+.*|Thinking Process:?)\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\n?\s*(content_copy|thumb_up|thumb_down|edit|more_vert|refresh|volume_up|share|Copy|Edit|Rerun)\s*$", re.IGNORECASE | re.MULTILINE),
    re.compile(r"\n?\s*\d{1,2}:\d{2}\s*(?:AM|PM)?\s*[·•]\s*[\d.]+s\s*$", re.IGNORECASE | re.MULTILINE),
)

_AI_STUDIO_ERROR_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"permission denied|check your account permissions|project settings", re.IGNORECASE),
        "Google AI Studio báo lỗi 'Permission denied' (tài khoản Google hoặc Project chưa có quyền chạy model đang chọn). "
        "Hãy bấm nút 'Gemini Web' → 'Mở cửa sổ đăng nhập Google AI Studio', chọn lại model miễn phí (như Gemini 2.5 Flash) "
        "hoặc chọn/tạo lại Google Cloud Project hợp lệ rồi thử gửi 1 câu trực tiếp trên web để xác nhận.",
    ),
    (
        re.compile(r"quota exceeded|resource has been exhausted|rate limit|too many requests", re.IGNORECASE),
        "Google AI Studio báo hết hạn mức (Quota exceeded / Rate limit). Vui lòng đợi vài phút hoặc đổi model/tài khoản Google khác.",
    ),
    (
        re.compile(r"an internal error has occurred|model is overloaded|service unavailable", re.IGNORECASE),
        "Máy chủ Google AI Studio đang quá tải hoặc gặp lỗi tạm thời. Vui lòng thử lại sau ít phút.",
    ),
]


def detect_ai_studio_error(text: str) -> str | None:
    """Phát hiện thông báo lỗi trả về trực tiếp trong khung chat Google AI Studio."""
    sample = (text or "").strip()
    if len(sample) > 400:
        return None
    for pat, msg_vi in _AI_STUDIO_ERROR_PATTERNS:
        if pat.search(sample):
            return f"{msg_vi}\n(Chi tiết gốc: {sample})"
    return None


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
        timeout_sec: float = 90.0,
        stable_sec: float = 1.5,
    ) -> None:
        self.session = session
        self.timeout_sec = float(timeout_sec)
        self.stable_sec = float(stable_sec)
        self._lock = asyncio.Lock()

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

                # a) Mở/tái sử dụng trang new_chat (giữ nguyên model mặc định đang chọn trên web)
                await page.goto(AI_STUDIO_NEW_CHAT_URL, wait_until="domcontentloaded", timeout=45_000)

                # Chờ Angular SPA của Google AI Studio tải xong & hiện ô nhập prompt (tối đa 25s)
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
                err_msg = detect_ai_studio_error(cleaned)
                if err_msg:
                    raise GeminiBridgeError(err_msg)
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
        """Chờ Angular SPA của Google AI Studio render xong và trả về locator ô nhập prompt hiển thị."""
        selectors = [
            'ms-prompt-input-wrapper textarea',
            'ms-autosize-textarea textarea',
            'textarea[aria-label*="prompt" i]',
            'textarea[placeholder*="Type" i]',
            'textarea[placeholder*="Start typing" i]',
            'textarea[placeholder*="Enter" i]',
            'textarea.textarea',
            'textarea',
            'div[contenteditable="true"][role="textbox"]',
            '[contenteditable="true"]',
            '[role="textbox"]',
        ]
        deadline = time.monotonic() + wait_sec
        while time.monotonic() < deadline:
            url = str(page.url or "").lower()
            if "accounts.google.com" in url or "/signin" in url or "servicelogin" in url:
                self.session._save_login_flag(False, url)
                raise GoogleSessionExpiredError(
                    "Phiên đăng nhập Google AI Studio đã hết hạn hoặc chưa đăng nhập. "
                    "Vui lòng bấm 'Mở cửa sổ đăng nhập Google AI Studio' để đăng nhập lại."
                )

            for sel in selectors:
                loc = page.locator(sel)
                try:
                    cnt = await loc.count()
                    for i in range(cnt):
                        cand = loc.nth(i)
                        if await cand.is_visible():
                            # Bỏ qua ô tìm kiếm nhỏ ở sidebar hoặc ô bị khóa
                            box = await cand.bounding_box()
                            if box and box.get("width", 0) >= 120 and box.get("height", 0) >= 18:
                                return cand
                except Exception:
                    continue

            await asyncio.sleep(0.35)

        raise GeminiBridgeError(
            "Không tìm thấy ô nhập prompt trên Google AI Studio sau 25 giây "
            f"(URL hiện tại: {page.url}). Hãy kiểm tra cửa sổ Chrome xem bạn đã đăng nhập xong hoặc có hộp thoại xác nhận nào cần bấm chưa."
        )

    async def _fill_prompt(self, page: Any, prompt: str, target: Any = None) -> None:
        if target is None:
            target = await self._wait_for_prompt_box(page, wait_sec=15.0)
        await target.click()
        try:
            await target.fill(prompt)
        except Exception:
            await page.keyboard.press("Control+A")
            await page.keyboard.insert_text(prompt)
        await asyncio.sleep(0.25)

    async def _trigger_run(self, page: Any) -> None:
        run_btn = page.locator(
            'button[aria-label="Run"], button[type="submit"]:has-text("Run"), ms-run-button button'
        ).first
        if await run_btn.count() > 0 and await run_btn.is_visible():
            try:
                is_disabled = await run_btn.is_disabled()
                if not is_disabled:
                    await run_btn.click()
                    return
            except Exception:
                pass
        # Dự phòng: gửi bằng phím tắt chuẩn của Google AI Studio (Ctrl+Enter)
        await page.keyboard.press("Control+Enter")

    async def _count_model_turns(self, page: Any) -> int:
        for sel in (
            'ms-chat-turn[data-turn-role="Model"]',
            '.model-prompt-container',
            'ms-text-chunk',
        ):
            cnt = await page.locator(sel).count()
            if cnt > 0:
                return int(cnt)
        return 0

    async def _is_generating(self, page: Any) -> bool:
        js = """
        () => {
            const stopSels = [
                'button[aria-label*="Stop" i]',
                'button[aria-label*="Cancel" i]',
                'ms-run-button button',
                '.stop-button',
                'mat-progress-spinner',
                'mat-progress-bar'
            ];
            for (const sel of stopSels) {
                for (const el of document.querySelectorAll(sel)) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) continue;
                    const txt = (el.innerText || el.textContent || '').toLowerCase();
                    const aria = (el.getAttribute('aria-label') || '').toLowerCase();
                    if (sel.includes('progress') || txt.includes('stop') || aria.includes('stop') || aria.includes('cancel')) {
                        return true;
                    }
                }
            }
            return false;
        }
        """
        try:
            return bool(await page.evaluate(js))
        except Exception:
            return False

    async def _extract_latest_model_text(self, page: Any) -> str:
        """Trích xuất TOÀN BỘ nội dung khối trả lời cuối cùng của Model, giữ nguyên 100% dấu xuống dòng."""
        js = """
        () => {
            const NOISE_SEL = [
                'button', 'mat-icon', '.turn-footer', '.actions-container',
                'ms-thought-chunk', '.thought-container', 'mat-expansion-panel',
                '.code-block-header', '.author-label', '.role-label'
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
                'ms-chat-turn[data-turn-role="Model"]',
                '.chat-turn-container.model',
                '.model-prompt-container'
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

            # Khi nút Stop đã biến mất, đã có phản hồi thật và nội dung ngừng đổi >= 2.0s -> hoàn tất
            if saw_response and not generating and not is_placeholder:
                if (time.monotonic() - last_change_at) >= max(self.stable_sec, 2.0):
                    return last_text

            await asyncio.sleep(0.3)

        if last_text.strip():
            return last_text
        raise GeminiTimeoutError(f"Quá thời gian chờ phản hồi từ Google AI Studio ({int(timeout_sec)} giây).")
