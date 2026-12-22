from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from core.models import ConnectionStatus, ProviderSpec
from core.subprocess_utils import no_window_kwargs


# 6 trạng thái hiển thị chuẩn trên giao diện Kết nối Nhà cung cấp
PROVIDER_BADGES: dict[str, tuple[str, str]] = {
    "ready": ("🟢 Sẵn sàng dịch", "#22c55e"),
    "setting_up": ("🟡 Đang thiết lập", "#eab308"),
    "downloading": ("🔵 Đang tải xuống", "#3b82f6"),
    "needs_login": ("🟠 Cần đăng nhập", "#f97316"),
    "error": ("🔴 Lỗi kết nối", "#ef4444"),
    "not_installed": ("⚪ Chưa cài đặt", "#94a3b8"),
}

# Các model Ollama tối ưu cho máy đích RTX 3050 (4 GB VRAM, bản Q4_K_M 3B-7B)
RECOMMENDED_OLLAMA_MODELS: list[tuple[str, str]] = [
    ("qwen2.5:3b", "Qwen 2.5 3B Q4_K_M (~1.9 GB · Nhanh, dịch Trung→Việt rất tốt · 4GB VRAM)"),
    ("qwen2.5:7b", "Qwen 2.5 7B Q4_K_M (~4.7 GB · Chính xác cao, dịch phim mượt)"),
    ("llama3.2:3b", "Llama 3.2 3B Q4_K_M (~2.0 GB · Nhẹ, đa ngôn ngữ Anh→Việt)"),
    ("gemma2:2b", "Gemma 2 2B Q4_K_M (~1.6 GB · Rất nhẹ, chạy mượt cả CPU)"),
]

# Các thư viện Python cốt lõi cần kiểm tra (module_name -> pip_package_name)
REQUIRED_PACKAGES: list[tuple[str, str]] = [
    ("httpx", "httpx"),
    ("keyring", "keyring"),
    ("edge_tts", "edge-tts"),
    ("playwright", "playwright"),
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
]

# Các nhà cung cấp trả phí (KHÔNG bao giờ tự động kích hoạt hay tự dùng)
PAID_PROVIDER_IDS: set[str] = {
    "openai",
    "anthropic",
    "deepseek",
    "grok",
    "qwen",
    "openrouter",
    "elevenlabs",
    "vbee",
    "fpt_ai",
    "zalo_ai",
    "minimax",
}


def format_bytes(num_bytes: int | float) -> str:
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.2f} {unit}" if unit in ("GB", "TB") else f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} B"


def resolve_ollama_binary() -> str | None:
    """Tìm file thực thi ollama.exe trên PATH hoặc thư mục cài đặt mặc định Windows."""
    found = shutil.which("ollama")
    if found:
        return found
    candidates: list[Path] = []
    local_app = os.environ.get("LOCALAPPDATA")
    if local_app:
        candidates.append(Path(local_app) / "Programs" / "Ollama" / "ollama.exe")
    prog_files = os.environ.get("ProgramFiles")
    if prog_files:
        candidates.append(Path(prog_files) / "Ollama" / "ollama.exe")
    for c in candidates:
        if c.is_file():
            return str(c)
    return None


def is_ollama_reachable(base_url: str = "http://127.0.0.1:11434", timeout: float = 1.5) -> bool:
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.get(f"{base_url.rstrip('/')}/api/tags")
            return r.status_code == 200
    except Exception:
        return False


def ensure_ollama_running(
    base_url: str = "http://127.0.0.1:11434",
    timeout_s: float = 12.0,
) -> tuple[bool, str]:
    """Tự động khởi động dịch vụ Ollama khi gặp lỗi WinError 10061 tại cổng 11434."""
    if is_ollama_reachable(base_url, timeout=1.5):
        return True, f"Ollama đang chạy tại {base_url}."

    exe = resolve_ollama_binary()
    if not exe:
        return (
            False,
            "Chưa cài đặt Ollama trên máy. Hãy tải từ https://ollama.com/download rồi bấm 'Kết nối lại'.",
        )

    try:
        kwargs = no_window_kwargs()
        if sys.platform == "win32":
            kwargs["creationflags"] = int(kwargs.get("creationflags", 0)) | subprocess.DETACHED_PROCESS
        subprocess.Popen(
            [exe, "serve"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=True,
            **kwargs,
        )
    except Exception as exc:
        return False, f"Không thể tự khởi động Ollama ({exe}): {exc}"

    deadline = time.monotonic() + max(2.0, timeout_s)
    while time.monotonic() < deadline:
        if is_ollama_reachable(base_url, timeout=1.0):
            return True, f"Đã tự động khởi động Ollama thành công tại {base_url}."
        time.sleep(0.5)

    return (
        False,
        f"Đã gọi '{exe} serve' nhưng cổng 11434 vẫn chưa phản hồi sau {int(timeout_s)}s (WinError 10061).",
    )


@dataclass
class ProviderDiagnostic:
    provider_id: str
    badge_key: str  # ready | setting_up | downloading | needs_login | error | not_installed
    message: str
    models_count: int = 0
    is_paid: bool = False


@dataclass
class EnvironmentReport:
    missing_packages: list[str] = field(default_factory=list)
    ollama_installed: bool = False
    ollama_running: bool = False
    ollama_models: list[str] = field(default_factory=list)
    diagnostics: dict[str, ProviderDiagnostic] = field(default_factory=dict)


class ProviderSetupManager:
    """Quản lý thiết lập tự động, kiểm tra kết nối, cài thành phần thiếu & tải/cập nhật model cho HVSub."""

    def __init__(self, registry: Any, session_manager: Any) -> None:
        self.registry = registry
        self.session_manager = session_manager

    @staticmethod
    def find_missing_packages() -> list[str]:
        missing: list[str] = []
        for mod_name, pip_name in REQUIRED_PACKAGES:
            if importlib.util.find_spec(mod_name) is None:
                missing.append(pip_name)
        return missing

    def list_ollama_installed_models(self, base_url: str = "http://127.0.0.1:11434") -> list[dict[str, Any]]:
        try:
            with httpx.Client(timeout=4.0) as client:
                r = client.get(f"{base_url.rstrip('/')}/api/tags")
                r.raise_for_status()
                return list(r.json().get("models", []))
        except Exception:
            return []

    def _safe_has_api_key(self, provider_id: str) -> bool:
        try:
            return bool(self.session_manager.has_api_key(provider_id))
        except Exception:
            return False

    def classify_provider_badge(self, spec: ProviderSpec, status: ConnectionStatus, message: str = "") -> str:
        """Ánh xạ trạng thái thực tế sang đúng 1 trong 6 badge chuẩn (không gọi mạng chặn UI)."""
        low = (message or "").lower()
        if not spec.implemented:
            return "not_installed"
        if spec.id == "ollama" and resolve_ollama_binary() is None and status != ConnectionStatus.CONNECTED:
            return "not_installed"
        if status == ConnectionStatus.CONNECTED:
            return "ready"
        if status == ConnectionStatus.EXPIRED:
            return "needs_login"
        if status == ConnectionStatus.ERROR:
            if "chưa đăng nhập" in low or "api key" in low or "401" in low or "hết hạn" in low:
                return "needs_login"
            return "error"
        if spec.auth_type == "api_key":
            return "needs_login" if not self._safe_has_api_key(spec.id) else "error"
        if spec.auth_type == "browser_session":
            return "needs_login"
        return "error" if ("10061" in low or "lỗi" in low or "error" in low) else "not_installed"

    def check_single_provider(
        self,
        spec: ProviderSpec,
        *,
        auto_start_ollama: bool = True,
    ) -> ProviderDiagnostic:
        is_paid = spec.id in PAID_PROVIDER_IDS
        if not spec.implemented:
            self.session_manager.set_status(spec.id, ConnectionStatus.UNIMPLEMENTED, "Chưa cài đặt / chưa triển khai.")
            return ProviderDiagnostic(spec.id, "not_installed", "Chưa cài đặt.", is_paid=is_paid)

        # Bảo toàn nguyên tắc: không tự gọi API trả phí khi chưa có API Key trong Windows Credential Manager
        if spec.auth_type == "api_key" and not self._safe_has_api_key(spec.id):
            msg = "Chưa nhập API Key (lưu an toàn bằng Windows Credential Manager)."
            self.session_manager.set_status(spec.id, ConnectionStatus.DISCONNECTED, msg)
            return ProviderDiagnostic(spec.id, "needs_login", msg, is_paid=is_paid)

        if spec.id == "ollama" and auto_start_ollama:
            base_url = str(spec.default_options.get("base_url", "http://127.0.0.1:11434"))
            ok_start, start_msg = ensure_ollama_running(base_url)
            if not ok_start:
                st = ConnectionStatus.DISCONNECTED if "Chưa cài đặt" in start_msg else ConnectionStatus.ERROR
                badge = "not_installed" if "Chưa cài đặt" in start_msg else "error"
                self.session_manager.set_status(spec.id, st, start_msg)
                return ProviderDiagnostic(spec.id, badge, start_msg, is_paid=False)

        try:
            prov = (
                self.registry.get_translate_provider(spec.id)
                if spec.kind == "translate"
                else self.registry.get_tts_provider(spec.id)
            )
            res = prov.check_connection()
            self.session_manager.set_status(spec.id, res.status, res.message)
            models_cnt = 0
            if res.ok and spec.kind == "translate":
                try:
                    models_cnt = len(prov.list_models())
                except Exception:
                    pass
            badge = self.classify_provider_badge(spec, res.status, res.message)
            return ProviderDiagnostic(spec.id, badge, res.message, models_count=models_cnt, is_paid=is_paid)
        except Exception as exc:
            err_msg = str(exc)
            self.session_manager.set_status(spec.id, ConnectionStatus.ERROR, err_msg)
            return ProviderDiagnostic(spec.id, "error", err_msg, is_paid=is_paid)

    def check_all_connections(
        self,
        *,
        auto_start_ollama: bool = True,
        on_progress: Callable[[int, int, str], None] | None = None,
        control: Any | None = None,
    ) -> EnvironmentReport:
        """Kiểm tra toàn bộ nhà cung cấp (giữ nguyên kết nối đang hoạt động, không tự dùng dịch vụ trả phí)."""
        specs = list(self.registry.list_specs(kind="translate")) + list(self.registry.list_specs(kind="tts"))
        total = max(1, len(specs))
        report = EnvironmentReport(
            missing_packages=self.find_missing_packages(),
            ollama_installed=resolve_ollama_binary() is not None,
        )

        for idx, spec in enumerate(specs, start=1):
            if control is not None:
                control.check_point()
            if on_progress:
                on_progress(idx - 1, total, f"Đang kiểm tra {spec.name} ({idx}/{total})...")
            diag = self.check_single_provider(spec, auto_start_ollama=auto_start_ollama)
            report.diagnostics[spec.id] = diag

        report.ollama_running = is_ollama_reachable()
        if report.ollama_running:
            report.ollama_models = [str(m.get("name", "")) for m in self.list_ollama_installed_models() if m.get("name")]

        if on_progress:
            ready_cnt = sum(1 for d in report.diagnostics.values() if d.badge_key == "ready")
            on_progress(total, total, f"Hoàn tất kiểm tra: {ready_cnt}/{total} nhà cung cấp sẵn sàng.")
        return report

    def install_missing_components(
        self,
        packages: list[str] | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        control: Any | None = None,
    ) -> tuple[bool, str]:
        """Cài đặt các thư viện Python còn thiếu vào đúng môi trường Python hiện tại (không ảnh hưởng run_hvsub)."""
        pkgs = list(packages) if packages is not None else self.find_missing_packages()
        if not pkgs:
            if on_progress:
                on_progress(1, 1, "Tất cả thành phần cốt lõi đã được cài đặt đầy đủ.")
            return True, "Tất cả thành phần cốt lõi đã được cài đặt đầy đủ."

        total = len(pkgs)
        installed: list[str] = []
        failed: list[str] = []
        for idx, pkg in enumerate(pkgs, start=1):
            if control is not None:
                control.check_point()
            if on_progress:
                on_progress(idx - 1, total, f"Đang cài đặt thư viện '{pkg}' ({idx}/{total})...")
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--quiet", pkg],
                capture_output=True,
                text=True,
                check=False,
                **no_window_kwargs(),
            )
            if proc.returncode == 0:
                installed.append(pkg)
            else:
                failed.append(f"{pkg}: {(proc.stderr or proc.stdout).strip()[:160]}")

        if on_progress:
            on_progress(total, total, f"Cài xong {len(installed)}/{total} thành phần.")
        if failed:
            return False, "Một số gói cài thất bại:\n" + "\n".join(failed)
        return True, f"Đã cài đặt thành công: {', '.join(installed)}."

    def pull_ollama_model(
        self,
        model_name: str,
        *,
        base_url: str = "http://127.0.0.1:11434",
        force_update: bool = False,
        on_progress: Callable[[int, int, str], None] | None = None,
        control: Any | None = None,
    ) -> tuple[bool, str]:
        """Tải hoặc cập nhật model Ollama theo luồng stream, hiển thị dung lượng & % tiến trình, không tải lại model đã có."""
        target = (model_name or "").strip()
        if not target:
            return False, "Tên model không được để trống."

        if on_progress:
            on_progress(0, 100, f"Đang kiểm tra dịch vụ Ollama trước khi tải {target}...")

        ok_start, start_msg = ensure_ollama_running(base_url)
        if not ok_start:
            return False, start_msg

        installed = [str(m.get("name", "")) for m in self.list_ollama_installed_models(base_url)]
        already_has = any(name == target or name.split(":")[0] == target and ":" not in target for name in installed)
        if already_has and not force_update:
            if on_progress:
                on_progress(100, 100, f"Model '{target}' đã có sẵn trên máy (bỏ qua tải lại).")
            return True, f"Model '{target}' đã có sẵn trên máy, không cần tải lại."

        action_label = "cập nhật" if force_update else "tải xuống"
        try:
            with httpx.Client(timeout=None) as client:
                with client.stream(
                    "POST",
                    f"{base_url.rstrip('/')}/api/pull",
                    json={"name": target, "stream": True},
                ) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if control is not None:
                            control.check_point()
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if ev.get("error"):
                            return False, f"Ollama báo lỗi khi {action_label} {target}: {ev['error']}"
                        status = str(ev.get("status") or "")
                        total_b = int(ev.get("total") or 0)
                        done_b = int(ev.get("completed") or 0)
                        if total_b > 0:
                            pct = min(99, int(round((done_b / total_b) * 100)))
                            msg = f"Đang {action_label} {target}: {format_bytes(done_b)} / {format_bytes(total_b)} ({pct}%) — {status}"
                            if on_progress:
                                on_progress(pct, 100, msg)
                        elif status and on_progress:
                            on_progress(5, 100, f"{target}: {status}")
        except Exception as exc:
            return False, f"Lỗi khi {action_label} model '{target}': {exc}"

        if on_progress:
            on_progress(100, 100, f"Đã {action_label} xong model '{target}'.")
        return True, f"Đã {action_label} thành công model '{target}'."

    def auto_setup(
        self,
        *,
        install_missing: bool = True,
        on_progress: Callable[[int, int, str], None] | None = None,
        control: Any | None = None,
    ) -> EnvironmentReport:
        """Thiết lập tự động 1 chạm: kiểm tra thư viện thiếu -> tự khởi động Ollama -> kiểm tra toàn bộ kết nối."""
        if on_progress:
            on_progress(5, 100, "Đang quét môi trường và thư viện phụ thuộc...")
        missing = self.find_missing_packages()
        if missing and install_missing:
            self.install_missing_components(missing, on_progress=None, control=control)

        if on_progress:
            on_progress(25, 100, "Đang kiểm tra và tự khởi động Ollama (cổng 11434) nếu đã cài...")
        if resolve_ollama_binary() is not None:
            ensure_ollama_running()

        def _sub_prog(cur: int, tot: int, msg: str) -> None:
            if on_progress and tot > 0:
                pct = 30 + int((cur / tot) * 70)
                on_progress(min(100, pct), 100, msg)

        return self.check_all_connections(auto_start_ollama=True, on_progress=_sub_prog, control=control)
