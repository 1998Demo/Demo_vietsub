from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from connectors.browser.session_manager import SessionManager
from core.config_manager import ConfigManager
from core.models import ConnectionStatus, ProviderSpec


class WebSessionDisabledError(PermissionError):
    """Chế độ phiên web đang TẮT mặc định — cần người dùng bật có xác nhận cảnh báo điều khoản."""


class UnsafeProfilePathError(ValueError):
    """Ngăn tuyệt đối việc mở thư mục profile Chrome cá nhân của người dùng."""


class ChromeConnector:
    """Trình kết nối Google Chrome thật cô lập bằng Playwright (channel='chrome').

    Nguyên tắc an toàn bắt buộc:
    - Luôn dùng profile riêng nằm trong %LOCALAPPDATA%\\HikariStudio\\browser_profiles\\<provider_id>.
    - Không bao giờ chạm vào profile Chrome cá nhân của người dùng.
    - Người dùng tự đăng nhập; ứng dụng không đọc/nhập/lưu mật khẩu và không vượt CAPTCHA/2FA/anti-bot.
    - Chế độ phiên web (browser_session) mặc định TẮT.
    """

    def __init__(
        self,
        config: ConfigManager,
        session_manager: SessionManager,
        playwright_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.config = config
        self.session_manager = session_manager
        self._playwright_factory = playwright_factory
        self._active_threads: dict[str, threading.Thread] = {}
        self._stop_events: dict[str, threading.Event] = {}

    @staticmethod
    def assert_isolated_profile(profile_dir: Path, profiles_root: Path) -> Path:
        resolved = profile_dir.resolve()
        root_resolved = profiles_root.resolve()
        if "google\\chrome\\user data" in str(resolved).lower():
            raise UnsafeProfilePathError("Cấm sử dụng profile Google Chrome cá nhân của người dùng.")
        try:
            resolved.relative_to(root_resolved)
        except ValueError as exc:
            raise UnsafeProfilePathError(
                f"Thư mục profile '{resolved}' phải nằm trong thư mục dữ liệu cô lập '{root_resolved}'."
            ) from exc
        return resolved

    def validate_open_policy(self, spec: ProviderSpec) -> str:
        """Kiểm tra chính sách trước khi mở trình duyệt và trả về URL đích."""
        if spec.auth_type == "browser_session" and not bool(self.config.get("web_session_mode_enabled", False)):
            raise WebSessionDisabledError(
                f"Chế độ dùng phiên web đang TẮT mặc định cho '{spec.name}'. "
                "Vui lòng vào Cài đặt đọc kỹ cảnh báo điều khoản dịch vụ nếu bạn vẫn muốn bật."
            )
        target_url = (spec.api_key_url or str(spec.default_options.get("login_url", "")) or "about:blank").strip()
        return target_url

    def _get_playwright_factory(self) -> Callable[[], Any]:
        if self._playwright_factory is not None:
            return self._playwright_factory
        from playwright.sync_api import sync_playwright  # type: ignore

        return sync_playwright

    def open_for_provider(
        self,
        spec: ProviderSpec,
        on_closed: Callable[[str], None] | None = None,
        on_error: Callable[[str, str], None] | None = None,
        blocking: bool = False,
    ) -> Path:
        """Mở cửa sổ Google Chrome cô lập cho nhà cung cấp.

        - Với nguồn API key: mở đúng trang tạo API key để người dùng tự đăng nhập & copy key dán vào app.
        - Với nguồn phiên web (khi đã bật): mở trang đăng nhập để người dùng tự đăng nhập.
        """
        target_url = self.validate_open_policy(spec)
        profile_dir = self.assert_isolated_profile(
            self.session_manager.profile_dir_for(spec.id),
            self.session_manager.profiles_root,
        )
        profile_dir.mkdir(parents=True, exist_ok=True)

        stop_ev = threading.Event()
        self._stop_events[spec.id] = stop_ev

        def _run() -> None:
            factory = self._get_playwright_factory()
            try:
                with factory() as p:
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(profile_dir),
                        channel="chrome",
                        headless=False,
                        viewport=None,
                    )
                    page = context.pages[0] if context.pages else context.new_page()
                    if target_url and target_url != "about:blank":
                        page.goto(target_url, wait_until="domcontentloaded")

                    closed_ev = threading.Event()
                    context.on("close", lambda: closed_ev.set())
                    while not closed_ev.is_set() and not stop_ev.is_set():
                        try:
                            page.wait_for_timeout(300)
                        except Exception:
                            break
                    try:
                        context.close()
                    except Exception:
                        pass
                if on_closed:
                    on_closed(spec.id)
            except Exception as exc:
                self.session_manager.set_status(spec.id, ConnectionStatus.ERROR, f"Lỗi mở Chrome: {exc}")
                if on_error:
                    on_error(spec.id, str(exc))

        if blocking:
            _run()
            return profile_dir

        t = threading.Thread(target=_run, name=f"HikariChrome-{spec.id}", daemon=True)
        self._active_threads[spec.id] = t
        t.start()
        return profile_dir

    def close_provider_browser(self, provider_id: str) -> None:
        ev = self._stop_events.get(provider_id)
        if ev:
            ev.set()

    def close_all(self) -> None:
        for ev in self._stop_events.values():
            ev.set()
