from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

GEMINI_WEB_URL = "https://gemini.google.com/app"
AI_STUDIO_NEW_CHAT_URL = GEMINI_WEB_URL
DEFAULT_PROFILE_DIR = Path(__file__).resolve().parent.parent.parent / "data" / "google_profile"


class GoogleBrowserSession:
    """Quản lý phiên trình duyệt Google nội bộ bằng Playwright `launch_persistent_context`.

    Nguyên tắc an toàn:
    - Lưu profile cô lập tại `./data/google_profile`, không chạm profile Chrome cá nhân.
    - Luôn mở `headless=False` khi đăng nhập để người dùng tự nhập tài khoản và xử lý 2FA.
    - Ứng dụng không đọc, không nhập, không lưu mật khẩu và không vượt CAPTCHA/chống bot.
    """

    def __init__(self, profile_dir: Path | str | None = None) -> None:
        self.profile_dir = Path(profile_dir) if profile_dir else DEFAULT_PROFILE_DIR
        self._status_file = self.profile_dir.parent / "google_profile_status.json"
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None
        self._headless: bool = False
        self._busy: bool = False
        self._logged_in: bool = self._load_saved_login_flag()
        self._last_checked_at: float = 0.0
        self._last_error: str = ""
        self._lifecycle_lock = asyncio.Lock()

    def _load_saved_login_flag(self) -> bool:
        try:
            if self._status_file.is_file():
                data = json.loads(self._status_file.read_text(encoding="utf-8"))
                return bool(data.get("logged_in", False))
        except Exception:
            pass
        return False

    def _save_login_flag(self, logged_in: bool, url: str = "") -> None:
        self._logged_in = bool(logged_in)
        self._last_checked_at = time.time()
        try:
            self._status_file.parent.mkdir(parents=True, exist_ok=True)
            self._status_file.write_text(
                json.dumps(
                    {
                        "logged_in": self._logged_in,
                        "last_url": url,
                        "checked_at": self._last_checked_at,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    @property
    def is_running(self) -> bool:
        return self._context is not None and self._page is not None and not self._is_page_closed()

    @property
    def is_busy(self) -> bool:
        return self._busy

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)

    def _is_page_closed(self) -> bool:
        if self._page is None:
            return True
        try:
            return bool(self._page.is_closed())
        except Exception:
            return True

    async def ensure_browser(self, headless: bool = False) -> Any:
        """Khởi động (hoặc tái sử dụng) trình duyệt với profile riêng `./data/google_profile`.

        - `headless=False`: hiện cửa sổ Chrome để người dùng tự đăng nhập & xử lý 2FA.
        - `headless=True`: chạy ẩn hoàn toàn dưới nền khi dịch (không bật cửa sổ đè màn hình).
        """
        async with self._lifecycle_lock:
            if self.is_running:
                if self._headless == headless:
                    return self._page
                # Chuyển chế độ hiển thị <-> ẩn: đóng context cũ để lưu cookie rồi mở lại đúng chế độ
                try:
                    await self._context.close()
                except Exception:
                    pass
                self._context = None
                self._page = None

            self.profile_dir.mkdir(parents=True, exist_ok=True)
            if "google\\chrome\\user data" in str(self.profile_dir.resolve()).lower():
                raise ValueError("Cấm sử dụng thư mục profile Chrome cá nhân của người dùng.")

            from playwright.async_api import async_playwright  # type: ignore

            if self._pw is None:
                self._pw = await async_playwright().start()

            args = [
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ]
            if headless:
                # Chrome 132+ dùng --headless=new (Playwright headless=True truyền --headless cũ gây exitCode=21)
                args.extend(["--headless=new", "--window-size=1366,900"])

            launch_kwargs: dict[str, Any] = {
                "user_data_dir": str(self.profile_dir),
                "headless": False,
                "viewport": {"width": 1366, "height": 900} if headless else None,
                "args": args,
            }
            try:
                self._context = await self._pw.chromium.launch_persistent_context(
                    channel="chrome",
                    **launch_kwargs,
                )
            except Exception as exc:
                logger.warning("Không mở được Google Chrome (channel='chrome'), chuyển sang Chromium: %s", exc)
                self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)

            self._headless = headless
            self._context.on("close", self._on_context_closed)
            pages = self._context.pages
            self._page = pages[0] if pages else await self._context.new_page()
            self._last_error = ""
            return self._page

    def _on_context_closed(self, *_args: Any) -> None:
        self._context = None
        self._page = None
        self._busy = False

    async def open_login_window(self) -> dict[str, Any]:
        """Mở cửa sổ Chrome (headless=False) trỏ tới Gemini (gemini.google.com) để người dùng tự đăng nhập & xử lý 2FA."""
        page = await self.ensure_browser(headless=False)
        try:
            await page.bring_to_front()
        except Exception:
            pass
        try:
            await page.goto(GEMINI_WEB_URL, wait_until="domcontentloaded", timeout=45_000)
        except Exception as exc:
            self._last_error = str(exc)
        logged = await self.check_logged_in(navigate_if_needed=False)
        return self.get_status() | {"logged_in": logged}

    async def check_logged_in(self, navigate_if_needed: bool = False) -> bool:
        """Kiểm tra phiên Gemini Web (gemini.google.com) còn sống hay đã bị đăng xuất."""
        if not self.is_running:
            return self._logged_in

        page = self._page
        try:
            url = str(page.url or "")
            if navigate_if_needed and "gemini.google.com" not in url:
                await page.goto(GEMINI_WEB_URL, wait_until="domcontentloaded", timeout=35_000)
                await asyncio.sleep(1.0)
                url = str(page.url or "")

            low_url = url.lower()
            if "accounts.google.com" in low_url or "/signin" in low_url or "ServiceLogin" in url:
                self._save_login_flag(False, url)
                return False

            if "gemini.google.com" in low_url:
                has_prompt = await page.locator(
                    'rich-textarea .ql-editor[contenteditable="true"], '
                    'div.ql-editor[contenteditable="true"], '
                    'div[contenteditable="true"][role="textbox"], '
                    'textarea'
                ).count()
                has_signin_btn = await page.locator(
                    'a:has-text("Sign in"), button:has-text("Sign in"), '
                    'a:has-text("Đăng nhập"), button:has-text("Đăng nhập"), '
                    'a[href*="accounts.google.com/ServiceLogin"]'
                ).count()
                if has_prompt > 0 and has_signin_btn == 0:
                    self._save_login_flag(True, url)
                    return True
                if has_signin_btn > 0:
                    self._save_login_flag(False, url)
                    return False

            return self._logged_in
        except Exception as exc:
            self._last_error = str(exc)
            return self._logged_in

    def get_status(self) -> dict[str, Any]:
        cur_url = ""
        if self.is_running:
            try:
                cur_url = str(self._page.url or "")
            except Exception:
                cur_url = ""
        return {
            "browser_running": self.is_running,
            "logged_in": self._logged_in,
            "busy": self._busy,
            "state": "busy" if self._busy else ("ready" if self._logged_in else "logged_out"),
            "current_url": cur_url,
            "profile_dir": str(self.profile_dir),
            "last_error": self._last_error,
        }

    async def close(self) -> None:
        async with self._lifecycle_lock:
            if self._context is not None:
                try:
                    await self._context.close()
                except Exception:
                    pass
                self._context = None
            self._page = None
            if self._pw is not None:
                try:
                    await self._pw.stop()
                except Exception:
                    pass
                self._pw = None
            self._busy = False
