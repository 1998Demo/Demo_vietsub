from __future__ import annotations

import compileall
import hashlib
import importlib.metadata
import importlib.util
import json
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from core.audio_engine import AudioEngine
from core.config_manager import ConfigManager
from core.model_hub import ModelHubManager
from core.provider_setup import (
    PAID_PROVIDER_IDS,
    ProviderSetupManager,
    ensure_ollama_running,
    format_bytes,
    is_ollama_reachable,
    resolve_ollama_binary,
)
from core.resource_manager.hardware import HardwareProfile, detect_hardware_profile
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskControl


# 7 trạng thái hiển thị chuẩn trong Trung tâm Cập nhật & Tài nguyên
RESOURCE_BADGES: dict[str, tuple[str, str]] = {
    "installed": ("🟢 Đã cài đặt", "#22c55e"),
    "downloading": ("🔵 Đang tải xuống", "#3b82f6"),
    "update_available": ("🟠 Có bản cập nhật", "#f97316"),
    "checking": ("🟡 Đang kiểm tra", "#eab308"),
    "error": ("🔴 Lỗi cài đặt", "#ef4444"),
    "not_installed": ("⚪ Chưa cài đặt", "#94a3b8"),
    "restart_required": ("🟣 Cần khởi động lại", "#a855f7"),
}

# Các thư mục/tệp dữ liệu người dùng TUYỆT ĐỐI bảo toàn khi cập nhật hoặc sửa chữa
PROTECTED_USER_PREFIXES = ("data/", "models/", "logs/", ".venv/", ".git/")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for p in path.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total


def parse_semver(ver: str) -> tuple[int, int, int]:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(ver or "0.0.0"))
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))


def load_app_version(root_dir: Path | None = None) -> dict[str, Any]:
    base = Path(root_dir) if root_dir else Path(__file__).resolve().parent.parent.parent
    vp = base / "config" / "version.json"
    if vp.is_file():
        try:
            return json.loads(vp.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {
        "app_name": "HVSub",
        "version": "2.4.0",
        "release_date": "",
        "channel": "stable",
        "min_python": "3.11",
        "update_feed_url": "",
        "auto_check_on_startup": True,
        "changelog": [],
    }


@dataclass
class ManagedResource:
    id: str
    name: str
    group: str  # software | runtime | translate_offline | translate_online | stt | tts | audio_sep | video_ocr | library | asset
    group_label: str
    current_version: str
    latest_version: str
    est_download_mb: float
    est_installed_mb: float
    actual_size_bytes: int
    install_path: str
    status: str  # installed | downloading | update_available | checking | error | not_installed | restart_required
    install_type: str  # zip | ollama | pip | external | builtin
    url: str = ""
    checksum_sha256: str = ""
    min_ram_gb: float = 0.0
    min_vram_gb: float = 0.0
    license: str = ""
    description: str = ""
    ollama_tag: str = ""
    pip_package: str = ""
    is_paid: bool = False


@dataclass
class InventorySnapshot:
    app_version: str
    python_version: str
    venv_active: bool
    source_files_count: int
    config_files_count: int
    total_models_detected: int
    installed_models_count: int
    total_disk_used_bytes: int
    hardware: HardwareProfile
    resources: list[ManagedResource] = field(default_factory=list)
    missing_items: list[str] = field(default_factory=list)
    broken_items: list[str] = field(default_factory=list)


@dataclass
class RepairReport:
    ok: bool
    checked_count: int
    fixed_items: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    log_path: str = ""


class ResourceUpdateManager:
    """Trung tâm Auto Update, Kiểm kê hệ thống, Quản lý Model AI, Tải xuống có Resume/SHA-256 & Tự động sửa chữa."""

    def __init__(
        self,
        config: ConfigManager,
        hub: ModelHubManager,
        registry: Any | None = None,
        session_manager: Any | None = None,
        audio_engine: AudioEngine | None = None,
    ) -> None:
        self.config = config
        self.hub = hub
        self.registry = registry
        self.session_manager = session_manager
        self.audio_engine = audio_engine or AudioEngine(str(config.get("ffmpeg_path", "ffmpeg")))
        self.provider_setup = (
            ProviderSetupManager(registry, session_manager)
            if (registry is not None and session_manager is not None)
            else None
        )

        self.root_dir = config.root_dir
        self.data_root = config.data_root
        self.version_file = self.root_dir / "config" / "version.json"
        self.resources_manifest_file = self.root_dir / "config" / "resources_manifest.json"
        self.models_manifest_file = self.root_dir / "config" / "models_manifest.json"
        self.installed_versions_file = self.data_root / "data" / "installed_versions.json"
        self.update_history_file = self.data_root / "data" / "update_history.json"
        self.backups_dir = self.data_root / "data" / "backups"
        self.logs_dir = self.data_root / "logs"

    # ------------------------------------------------------------------
    # Đọc / ghi Version, Installed Versions & Update History
    # ------------------------------------------------------------------
    def get_version_info(self) -> dict[str, Any]:
        return load_app_version(self.root_dir)

    def load_installed_versions(self) -> dict[str, Any]:
        if self.installed_versions_file.is_file():
            try:
                return json.loads(self.installed_versions_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def record_installed_version(
        self,
        res_id: str,
        version: str,
        install_path: str,
        size_bytes: int = 0,
        sha256: str = "",
    ) -> None:
        data = self.load_installed_versions()
        data[res_id] = {
            "version": version,
            "install_path": install_path,
            "size_bytes": int(size_bytes),
            "sha256": sha256,
            "updated_at": _now_iso(),
        }
        self.installed_versions_file.parent.mkdir(parents=True, exist_ok=True)
        self.installed_versions_file.write_text(
            json.dumps(data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def load_update_history(self) -> list[dict[str, Any]]:
        if self.update_history_file.is_file():
            try:
                return list(json.loads(self.update_history_file.read_text(encoding="utf-8")))
            except Exception:
                pass
        return []

    def append_history(self, action: str, target: str, status: str, detail: str) -> None:
        hist = self.load_update_history()
        hist.insert(
            0,
            {
                "timestamp": _now_iso(),
                "action": action,
                "target": target,
                "status": status,
                "detail": detail[:400],
            },
        )
        self.update_history_file.parent.mkdir(parents=True, exist_ok=True)
        self.update_history_file.write_text(
            json.dumps(hist[:200], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    # ------------------------------------------------------------------
    # 1. Quét & Kiểm kê toàn bộ dự án (100% dữ liệu thật, không giả lập)
    # ------------------------------------------------------------------
    def _detect_ffmpeg_version(self) -> tuple[bool, str, str]:
        ff = self.audio_engine._resolve_ffmpeg()
        if not ff:
            return (False, "", "")
        try:
            proc = subprocess.run(
                [ff, "-version"],
                capture_output=True,
                text=True,
                timeout=4,
                check=False,
                **no_window_kwargs(),
            )
            first = (proc.stdout or "").splitlines()[0] if proc.stdout else ""
            m = re.search(r"ffmpeg version\s+([^\s]+)", first, re.IGNORECASE)
            return (True, m.group(1) if m else "Đã cài", ff)
        except Exception:
            return (True, "Đã cài", ff)

    def scan_inventory(self) -> InventorySnapshot:
        """Quét thực tế mã nguồn, cấu hình, Python/.venv, thư viện, FFmpeg, Ollama, model AI & phần cứng."""
        vinfo = self.get_version_info()
        app_ver = str(vinfo.get("version", "2.4.0"))
        hw = detect_hardware_profile(self.hub.models_root)
        installed_meta = self.load_installed_versions()

        src_files: list[Path] = []
        for _top_py in self.root_dir.glob("*.py"):
            src_files.append(_top_py)
        for _sub_name in ("core", "providers", "connectors", "ui", "database"):
            _sub_dir = self.root_dir / _sub_name
            if _sub_dir.is_dir():
                for _p in _sub_dir.rglob("*.py"):
                    if "__pycache__" not in _p.parts:
                        src_files.append(_p)
        cfg_files = list((self.root_dir / "config").glob("*.json")) if (self.root_dir / "config").exists() else []
        venv_dir = self.root_dir / ".venv"
        venv_active = venv_dir.is_dir() or (sys.prefix != sys.base_prefix)

        resources: list[ManagedResource] = []
        missing_items: list[str] = []
        broken_items: list[str] = []

        # A. Phần mềm & Runtime cốt lõi
        ff_ok, ff_ver, ff_path = self._detect_ffmpeg_version()
        ffprobe_path = self.audio_engine._resolve_ffprobe() or ""
        resources.append(
            ManagedResource(
                id="hvsub-core",
                name="HVSub Core Application",
                group="software",
                group_label="Phần mềm",
                current_version=app_ver,
                latest_version=app_ver,
                est_download_mb=25,
                est_installed_mb=25,
                actual_size_bytes=sum(p.stat().st_size for p in src_files if p.is_file()),
                install_path=str(self.root_dir),
                status="installed",
                install_type="builtin",
                url="https://github.com/1998Demo/Demo_vietsub",
                description=f"{len(src_files)} file mã nguồn Python · {len(cfg_files)} file cấu hình.",
            )
        )
        resources.append(
            ManagedResource(
                id="ffmpeg-runtime",
                name="FFmpeg & FFprobe",
                group="runtime",
                group_label="Thư viện & Runtime",
                current_version=ff_ver if ff_ok else "Chưa cài",
                latest_version="7.0+",
                est_download_mb=140,
                est_installed_mb=140,
                actual_size_bytes=Path(ff_path).stat().st_size if (ff_path and Path(ff_path).is_file()) else 0,
                install_path=ff_path or "Chưa tìm thấy",
                status="installed" if (ff_ok and ffprobe_path) else "error",
                install_type="external",
                url="https://www.gyan.dev/ffmpeg/builds/",
                description="Giải mã video, Filmstrip Timeline, Audio Mixer & Export.",
            )
        )
        if not ff_ok:
            missing_items.append("FFmpeg")
        if not ffprobe_path:
            missing_items.append("FFprobe")

        ollama_bin = resolve_ollama_binary()
        ollama_up = is_ollama_reachable(timeout=0.8) if ollama_bin else False
        ollama_models_raw = (
            self.provider_setup.list_ollama_installed_models() if (self.provider_setup and ollama_up) else []
        )
        ollama_model_names = {str(m.get("name", "")) for m in ollama_models_raw}
        ollama_model_sizes = {str(m.get("name", "")): int(m.get("size") or 0) for m in ollama_models_raw}
        resources.append(
            ManagedResource(
                id="ollama-runtime",
                name="Ollama Local LLM Runtime",
                group="runtime",
                group_label="Thư viện & Runtime",
                current_version="Đang chạy (:11434)" if ollama_up else ("Đã cài (chưa chạy)" if ollama_bin else "Chưa cài"),
                latest_version="0.5+",
                est_download_mb=350,
                est_installed_mb=350,
                actual_size_bytes=0,
                install_path=ollama_bin or "Chưa cài đặt",
                status="installed" if ollama_bin else "not_installed",
                install_type="external",
                url="https://ollama.com/download",
                description="Chạy model dịch offline Q4_K_M trên GPU 4GB VRAM hoặc CPU.",
            )
        )

        # B. Thư viện Python thực tế (đọc từ requirements.txt + runtime AI)
        core_pkgs = [
            ("PySide6", "PySide6", "Giao diện Desktop Qt6"),
            ("httpx", "httpx", "HTTP Client cho API & tải model"),
            ("keyring", "keyring", "Lưu API Key bằng Windows Credential Manager"),
            ("edge-tts", "edge_tts", "Microsoft Edge-TTS miễn phí"),
            ("playwright", "playwright", "Trình kết nối Chrome cô lập & Gemini Web Bridge"),
            ("fastapi", "fastapi", "Local OpenAI-compatible Server (:2052)"),
            ("uvicorn", "uvicorn", "ASGI Server cho Gemini Web Bridge"),
            ("torch", "torch", "PyTorch (tùy chọn tăng tốc CUDA)"),
            ("onnxruntime", "onnxruntime", "ONNX Runtime cho OCR / VAD / Audio Separation"),
        ]
        for dist, mod, desc in core_pkgs:
            try:
                ver = importlib.metadata.version(dist)
                st = "installed"
            except importlib.metadata.PackageNotFoundError:
                if dist == "onnxruntime":
                    try:
                        ver = importlib.metadata.version("onnxruntime-gpu")
                        st = "installed"
                    except importlib.metadata.PackageNotFoundError:
                        ver = "Chưa cài"
                        st = "not_installed"
                else:
                    ver = "Chưa cài"
                    st = "not_installed"
                    if dist in ("PySide6", "httpx", "keyring", "edge-tts", "playwright", "fastapi", "uvicorn"):
                        missing_items.append(f"pip:{dist}")
            resources.append(
                ManagedResource(
                    id=f"pkg-{dist.lower()}",
                    name=f"Python: {dist}",
                    group="library",
                    group_label="Thư viện Python",
                    current_version=ver,
                    latest_version="Ổn định",
                    est_download_mb=15,
                    est_installed_mb=30,
                    actual_size_bytes=0,
                    install_path=str(venv_dir if venv_dir.exists() else Path(sys.executable).parent),
                    status=st,
                    install_type="pip",
                    pip_package=dist,
                    description=desc,
                )
            )

        # C. Model AI Offline từ config/models.json (kho HuggingFace đã có sẵn trong dự án)
        for asset in self.hub.list_assets():
            adir = self.hub.asset_dir(asset)
            inst = self.hub.is_installed(asset)
            sz = dir_size_bytes(adir) if inst else 0
            grp = "stt" if asset.category in ("stt_whisper", "stt_funasr") else (
                "audio_sep" if asset.category == "audio_sep" else (
                    "video_ocr" if asset.category in ("ocr", "inpaint") else (
                        "translate_offline" if asset.category == "translate" else "audio_sep"
                    )
                )
            )
            rec = installed_meta.get(asset.id, {})
            resources.append(
                ManagedResource(
                    id=asset.id,
                    name=asset.name,
                    group=grp,
                    group_label=asset.category_label,
                    current_version=str(rec.get("version", "1.0")) if inst else "Chưa cài",
                    latest_version="1.0",
                    est_download_mb=round(sz / (1024 * 1024), 1) if sz > 0 else 250.0,
                    est_installed_mb=round(sz / (1024 * 1024), 1) if sz > 0 else 300.0,
                    actual_size_bytes=sz,
                    install_path=str(adir),
                    status="installed" if inst else "not_installed",
                    install_type="zip" if asset.archive_type == "zip" else "external",
                    url=asset.url,
                    min_ram_gb=4.0,
                    min_vram_gb=2.0 if "VRAM" in asset.vram_note else 0.0,
                    license="Open Source",
                    description=f"{asset.description} ({asset.vram_note})".strip(),
                )
            )

        # D. Model bổ sung từ config/models_manifest.json (Ollama, Faster-Whisper, Piper, Kokoro, VieNeu, Real-ESRGAN, RIFE...)
        if self.models_manifest_file.is_file():
            try:
                m_raw = json.loads(self.models_manifest_file.read_text(encoding="utf-8"))
            except Exception:
                m_raw = {}
            seen_ids = {r.id for r in resources}
            for item in m_raw.get("models", []):
                mid = str(item.get("id", ""))
                if not mid or mid in seen_ids:
                    continue
                itype = str(item.get("install_type", "external"))
                inst = False
                sz = 0
                cur_v = "Chưa cài"
                ipath = str(item.get("install_dir", ""))

                if itype == "ollama":
                    tag = str(item.get("ollama_tag", ""))
                    matched = next((n for n in ollama_model_names if n == tag or n.startswith(tag + ":")), "")
                    if matched:
                        inst = True
                        sz = ollama_model_sizes.get(matched, 0)
                        cur_v = str(item.get("version", "Đã tải"))
                        ipath = f"Ollama ({matched})"
                elif itype == "pip":
                    pkg = str(item.get("pip_package", ""))
                    try:
                        cur_v = importlib.metadata.version(pkg)
                        inst = True
                        ipath = str(venv_dir)
                    except Exception:
                        inst = False
                else:
                    p_cand = self.data_root / ipath if ipath else self.hub.models_root / mid
                    if p_cand.exists() and any(p_cand.iterdir()):
                        inst = True
                        sz = dir_size_bytes(p_cand)
                        cur_v = str(item.get("version", "Đã cài"))
                    ipath = str(p_cand)

                resources.append(
                    ManagedResource(
                        id=mid,
                        name=str(item.get("name", mid)),
                        group=str(item.get("group", "translate_offline")),
                        group_label=str(item.get("group_label", "Model AI")),
                        current_version=cur_v,
                        latest_version=str(item.get("version", "1.0")),
                        est_download_mb=float(item.get("est_download_mb", 0)),
                        est_installed_mb=float(item.get("est_installed_mb", 0)),
                        actual_size_bytes=sz,
                        install_path=ipath,
                        status="installed" if inst else "not_installed",
                        install_type=itype,
                        url=str(item.get("url", "")),
                        checksum_sha256=str(item.get("checksum_sha256", "")),
                        min_ram_gb=float(item.get("min_ram_gb", 0)),
                        min_vram_gb=float(item.get("min_vram_gb", 0)),
                        license=str(item.get("license", "")),
                        description=str(item.get("description", "")),
                        ollama_tag=str(item.get("ollama_tag", "")),
                        pip_package=str(item.get("pip_package", "")),
                    )
                )

        # E. Nhà cung cấp Dịch thuật Online & Lồng tiếng từ ProviderRegistry
        if self.registry is not None:
            for spec in self.registry.list_specs(kind="translate"):
                if spec.id == "mock_translate":
                    continue
                st_key = "installed" if spec.implemented else "not_installed"
                if self.session_manager is not None and spec.implemented:
                    st, _ = self.session_manager.get_status(spec)
                    if st.value == "lỗi":
                        st_key = "error"
                resources.append(
                    ManagedResource(
                        id=f"prov-tr-{spec.id}",
                        name=spec.name,
                        group="translate_online" if spec.auth_type != "local" else "translate_offline",
                        group_label="Dịch thuật Online" if spec.auth_type != "local" else "Dịch thuật Offline",
                        current_version="Adapter sẵn sàng" if spec.implemented else "Chưa cài",
                        latest_version=app_ver,
                        est_download_mb=0,
                        est_installed_mb=0,
                        actual_size_bytes=0,
                        install_path=spec.adapter,
                        status=st_key,
                        install_type="builtin",
                        url=spec.api_key_url,
                        description=spec.description,
                        is_paid=(spec.id in PAID_PROVIDER_IDS),
                    )
                )
            for spec in self.registry.list_specs(kind="tts"):
                if spec.id == "mock_tts":
                    continue
                resources.append(
                    ManagedResource(
                        id=f"prov-tts-{spec.id}",
                        name=spec.name,
                        group="tts",
                        group_label="Lồng tiếng & TTS",
                        current_version="Adapter sẵn sàng" if spec.implemented else "Chưa triển khai",
                        latest_version=app_ver,
                        est_download_mb=0,
                        est_installed_mb=0,
                        actual_size_bytes=0,
                        install_path=spec.adapter,
                        status="installed" if spec.implemented else "not_installed",
                        install_type="builtin",
                        url=spec.api_key_url,
                        description=spec.description,
                        is_paid=(spec.id in PAID_PROVIDER_IDS),
                    )
                )

        # F. Tài nguyên giao diện & file khởi chạy
        launcher = self.root_dir / "run_hvsub.bat"
        if not launcher.is_file():
            broken_items.append("Thiếu run_hvsub.bat")
        resources.append(
            ManagedResource(
                id="run-hvsub-launcher",
                name="Trình khởi chạy run_hvsub.bat",
                group="asset",
                group_label="Tài nguyên ứng dụng",
                current_version=app_ver if launcher.is_file() else "Thiếu",
                latest_version=app_ver,
                est_download_mb=0.1,
                est_installed_mb=0.1,
                actual_size_bytes=launcher.stat().st_size if launcher.is_file() else 0,
                install_path=str(launcher),
                status="installed" if launcher.is_file() else "error",
                install_type="builtin",
                description="Script khởi động HVSub 1 chạm trên Windows.",
            )
        )
        resources.append(
            ManagedResource(
                id="ui-theme-icons",
                name="Theme Dynamic Gradient & Bộ Icon 3D SVG",
                group="asset",
                group_label="Tài nguyên ứng dụng",
                current_version=app_ver,
                latest_version=app_ver,
                est_download_mb=0.5,
                est_installed_mb=0.5,
                actual_size_bytes=dir_size_bytes(self.root_dir / "ui"),
                install_path=str(self.root_dir / "ui"),
                status="installed",
                install_type="builtin",
                description="Theme Black Red / Black Orange Gradient, Glassmorphism & icon SVG 3D.",
            )
        )

        ai_models = [r for r in resources if r.group in ("translate_offline", "stt", "tts", "audio_sep", "video_ocr") and not r.id.startswith("prov-")]
        installed_models = [r for r in ai_models if r.status == "installed"]
        total_disk = dir_size_bytes(self.hub.models_root) + sum(r.actual_size_bytes for r in ai_models if r.install_type == "ollama")

        return InventorySnapshot(
            app_version=app_ver,
            python_version=platform.python_version(),
            venv_active=venv_active,
            source_files_count=len(src_files),
            config_files_count=len(cfg_files),
            total_models_detected=len(ai_models),
            installed_models_count=len(installed_models),
            total_disk_used_bytes=total_disk,
            hardware=hw,
            resources=resources,
            missing_items=missing_items,
            broken_items=broken_items,
        )

    # ------------------------------------------------------------------
    # 5. Trình tải xuống hỗ trợ Resume (HTTP Range), SHA-256, MB/s, ETA
    # ------------------------------------------------------------------
    def download_resource(
        self,
        res: ManagedResource,
        *,
        force: bool = False,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[bool, str]:
        if res.status == "installed" and not force:
            if on_progress:
                on_progress(100, 100, f"'{res.name}' đã được cài đặt sẵn (bỏ qua tải lại).")
            return True, f"'{res.name}' đã có sẵn, không cần tải lại."

        if res.install_type == "ollama":
            if self.provider_setup is None:
                return False, "Chưa khởi tạo ProviderSetupManager để tải model Ollama."
            ok, msg = self.provider_setup.pull_ollama_model(
                res.ollama_tag or res.id,
                force_update=force,
                on_progress=on_progress,
                control=control,
            )
            self.append_history("Tải/Cập nhật Model Ollama", res.name, "Thành công" if ok else "Lỗi", msg)
            return ok, msg

        if res.install_type == "pip":
            pkg = res.pip_package or res.id
            if on_progress:
                on_progress(10, 100, f"Đang cài thư viện Python '{pkg}'...")
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", "--upgrade" if force else "--quiet", pkg],
                capture_output=True,
                text=True,
                check=False,
                **no_window_kwargs(),
            )
            ok = proc.returncode == 0
            msg = f"Đã cài '{pkg}' thành công." if ok else f"Cài '{pkg}' thất bại: {(proc.stderr or proc.stdout).strip()[:200]}"
            if on_progress:
                on_progress(100, 100, msg)
            self.append_history("Cài thư viện", pkg, "Thành công" if ok else "Lỗi", msg)
            return ok, msg

        if res.install_type == "zip":
            return self._download_zip_with_resume_and_sha256(res, control=control, on_progress=on_progress)

        return False, f"Tài nguyên '{res.name}' là kho phát hành ngoài ({res.url}). Hãy mở trang chính thức để tải."

    def _download_zip_with_resume_and_sha256(
        self,
        res: ManagedResource,
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[bool, str]:
        target_dir = Path(res.install_path)
        target_dir.parent.mkdir(parents=True, exist_ok=True)
        part_zip = target_dir.parent / f"{res.id}.download.part"

        existing_bytes = part_zip.stat().st_size if part_zip.is_file() else 0
        headers: dict[str, str] = {}
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        t0 = time.monotonic()
        session_bytes = 0
        try:
            with httpx.Client(timeout=120.0, follow_redirects=True) as client:
                with client.stream("GET", res.url, headers=headers) as resp:
                    if resp.status_code == 416 and existing_bytes > 0:
                        # Đã tải trọn vẹn file .part trước đó
                        total_bytes = existing_bytes
                        downloaded = existing_bytes
                    else:
                        resp.raise_for_status()
                        resumed = resp.status_code == 206 and existing_bytes > 0
                        mode = "ab" if resumed else "wb"
                        downloaded = existing_bytes if resumed else 0
                        content_len = int(resp.headers.get("content-length") or 0)
                        total_bytes = (downloaded + content_len) if content_len > 0 else 0

                        with part_zip.open(mode) as fh:
                            for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                                if control:
                                    control.check_point()
                                if not chunk:
                                    continue
                                fh.write(chunk)
                                downloaded += len(chunk)
                                session_bytes += len(chunk)
                                elapsed = max(0.05, time.monotonic() - t0)
                                speed_mb = (session_bytes / (1024 * 1024)) / elapsed
                                eta_txt = ""
                                if total_bytes > downloaded and speed_mb > 0.01:
                                    rem_s = int((total_bytes - downloaded) / (speed_mb * 1024 * 1024))
                                    eta_txt = f" · Còn ~{rem_s}s"
                                if on_progress:
                                    if total_bytes > 0:
                                        pct = min(92, int((downloaded / total_bytes) * 92))
                                        on_progress(
                                            pct,
                                            100,
                                            f"{res.name}: {format_bytes(downloaded)} / {format_bytes(total_bytes)} · {speed_mb:.2f} MB/s{eta_txt}",
                                        )
                                    else:
                                        on_progress(
                                            40,
                                            100,
                                            f"{res.name}: {format_bytes(downloaded)} · {speed_mb:.2f} MB/s",
                                        )

            if control:
                control.check_point()
            if on_progress:
                on_progress(94, 100, f"Đang xác minh SHA-256 cho {res.name}...")

            actual_sha = compute_sha256(part_zip)
            if res.checksum_sha256 and actual_sha.lower() != res.checksum_sha256.lower():
                part_zip.unlink(missing_ok=True)
                err = f"Sai mã kiểm tra SHA-256 cho {res.name} (file tải bị lỗi, đã xóa file hỏng)."
                self.append_history("Xác minh SHA-256", res.name, "Lỗi", err)
                return False, err

            if on_progress:
                on_progress(97, 100, f"Đang giải nén an toàn {res.name}...")
            if target_dir.exists():
                shutil.rmtree(target_dir, ignore_errors=True)
            ModelHubManager._safe_extract_zip(part_zip, target_dir)
            (target_dir / ".installed.json").write_text(
                json.dumps(
                    {
                        "id": res.id,
                        "name": res.name,
                        "version": res.latest_version,
                        "sha256": actual_sha,
                        "url": res.url,
                        "installed_at": _now_iso(),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            part_zip.unlink(missing_ok=True)
            sz = dir_size_bytes(target_dir)
            self.record_installed_version(res.id, res.latest_version, str(target_dir), sz, actual_sha)
            if on_progress:
                on_progress(100, 100, f"Đã cài đặt xong {res.name} ({format_bytes(sz)}).")
            self.append_history("Tải & Cài đặt", res.name, "Thành công", f"SHA-256: {actual_sha[:16]}... · {format_bytes(sz)}")
            return True, f"Đã cài đặt thành công '{res.name}'."
        except Exception as exc:
            self.append_history("Tải & Cài đặt", res.name, "Lỗi", str(exc))
            return False, f"Lỗi tải '{res.name}': {exc}"

    # ------------------------------------------------------------------
    # 7. Auto Update từ gói ZIP cục bộ hoặc Feed URL + Backup & Rollback
    # ------------------------------------------------------------------
    def check_software_update(self) -> dict[str, Any]:
        """Kiểm tra bản cập nhật từ update_feed_url nếu đã cấu hình; không giả lập phiên bản mới."""
        vinfo = self.get_version_info()
        cur_ver = str(vinfo.get("version", "2.4.0"))
        feed_url = str(vinfo.get("update_feed_url", "") or "").strip()
        if not feed_url:
            return {
                "has_update": False,
                "current_version": cur_ver,
                "latest_version": cur_ver,
                "changelog": vinfo.get("changelog", []),
                "message": "Chưa cấu hình máy chủ phát hành từ xa. Bạn có thể cập nhật trực tiếp bằng gói ZIP cục bộ.",
            }
        try:
            with httpx.Client(timeout=8.0) as client:
                r = client.get(feed_url)
                r.raise_for_status()
                remote = r.json()
            rem_ver = str(remote.get("version", cur_ver))
            has_upd = parse_semver(rem_ver) > parse_semver(cur_ver)
            return {
                "has_update": has_upd,
                "current_version": cur_ver,
                "latest_version": rem_ver,
                "download_url": str(remote.get("download_url", "")),
                "sha256": str(remote.get("sha256", "")),
                "changelog": remote.get("changelog", []),
                "message": f"Có bản mới v{rem_ver}!" if has_upd else f"HVSub v{cur_ver} đang là phiên bản mới nhất.",
            }
        except Exception as exc:
            return {
                "has_update": False,
                "current_version": cur_ver,
                "latest_version": cur_ver,
                "changelog": vinfo.get("changelog", []),
                "message": f"Không thể kết nối máy chủ cập nhật: {exc}",
            }

    def apply_zip_update(
        self,
        zip_path: Path,
        *,
        expected_sha256: str = "",
        is_busy_fn: Callable[[], bool] | None = None,
    ) -> tuple[bool, str]:
        """Cập nhật HVSub từ gói ZIP cục bộ: xác minh SHA-256 -> sao lưu -> áp dụng -> tự kiểm tra -> tự Rollback nếu lỗi."""
        if is_busy_fn is not None and is_busy_fn():
            return False, "Không thể cập nhật trong lúc đang chạy tác vụ dịch, lồng tiếng hoặc xuất video."

        zp = Path(zip_path)
        if not zp.is_file():
            return False, f"Không tìm thấy gói cập nhật ZIP: {zp}"

        actual_sha = compute_sha256(zp)
        if expected_sha256 and actual_sha.lower() != expected_sha256.lower():
            return False, "Gói cập nhật không khớp mã kiểm tra SHA-256 (đã hủy để bảo vệ phần mềm)."

        cur_ver = str(self.get_version_info().get("version", "2.4.0"))
        backup_dir = self.backups_dir / f"v{cur_ver}_{int(time.time())}"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backed_up_files: list[str] = []
        newly_added_files: list[str] = []

        try:
            with tempfile.TemporaryDirectory(prefix="hvsub_upd_") as tmp:
                tmp_root = Path(tmp)
                ModelHubManager._safe_extract_zip(zp, tmp_root)

                # Hỗ trợ cả ZIP có 1 thư mục bọc ngoài duy nhất hoặc chứa trực tiếp file nguồn
                entries = list(tmp_root.iterdir())
                src_root = entries[0] if (len(entries) == 1 and entries[0].is_dir()) else tmp_root

                for src_file in src_root.rglob("*"):
                    if not src_file.is_file():
                        continue
                    rel = src_file.relative_to(src_root).as_posix()
                    # Bảo toàn 100% dữ liệu người dùng, model AI, logs, .venv, .git
                    if any(rel.startswith(pref) for pref in PROTECTED_USER_PREFIXES):
                        continue
                    dst = self.root_dir / rel
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    if dst.exists():
                        bk_dst = backup_dir / rel
                        bk_dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(dst, bk_dst)
                        backed_up_files.append(rel)
                    else:
                        newly_added_files.append(rel)
                    shutil.copy2(src_file, dst)

            # Lưu metadata backup để hỗ trợ Rollback thủ công sau này
            (backup_dir / ".backup_manifest.json").write_text(
                json.dumps(
                    {
                        "from_version": cur_ver,
                        "backed_up_files": backed_up_files,
                        "newly_added_files": newly_added_files,
                        "created_at": _now_iso(),
                        "zip_sha256": actual_sha,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

            # Tự kiểm tra cú pháp các file .py vừa cập nhật (chắc chắn bắt mọi SyntaxError)
            py_changed = [self.root_dir / r for r in (*backed_up_files, *newly_added_files) if r.endswith(".py")]
            for pyf in py_changed:
                compile(pyf.read_text(encoding="utf-8"), str(pyf), "exec")

            new_ver = str(self.get_version_info().get("version", cur_ver))
            msg = f"Đã cập nhật thành công ({len(backed_up_files) + len(newly_added_files)} file · v{cur_ver} → v{new_ver}). Dữ liệu người dùng được giữ nguyên."
            self.append_history("Cập nhật phần mềm", f"v{cur_ver} → v{new_ver}", "Thành công", msg)
            return True, msg
        except Exception as exc:
            # Tự động Rollback ngay lập tức nếu cập nhật thất bại
            self._restore_backup_dir(backup_dir)
            err = f"Cập nhật thất bại ({exc}) — Đã tự động khôi phục (Rollback) về phiên bản v{cur_ver} an toàn."
            self.append_history("Cập nhật & Rollback", f"v{cur_ver}", "Rollback", err)
            return False, err

    def _restore_backup_dir(self, backup_dir: Path) -> int:
        man_file = backup_dir / ".backup_manifest.json"
        if not man_file.is_file():
            return 0
        man = json.loads(man_file.read_text(encoding="utf-8"))
        restored = 0
        for rel in man.get("newly_added_files", []):
            p = self.root_dir / rel
            if p.is_file():
                p.unlink(missing_ok=True)
        for rel in man.get("backed_up_files", []):
            src = backup_dir / rel
            if src.is_file():
                dst = self.root_dir / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                restored += 1
        return restored

    def rollback_last_update(self) -> tuple[bool, str]:
        """Khôi phục phiên bản trước từ bản sao lưu gần nhất trong data/backups/."""
        if not self.backups_dir.is_dir():
            return False, "Chưa có bản sao lưu nào để khôi phục."
        bks = sorted(
            [d for d in self.backups_dir.iterdir() if d.is_dir() and (d / ".backup_manifest.json").is_file()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not bks:
            return False, "Chưa có bản sao lưu hợp lệ nào trong data/backups/."
        latest = bks[0]
        count = self._restore_backup_dir(latest)
        msg = f"Đã khôi phục {count} file từ bản sao lưu '{latest.name}'. Vui lòng khởi động lại HVSub."
        self.append_history("Rollback thủ công", latest.name, "Thành công", msg)
        return True, msg

    # ------------------------------------------------------------------
    # 8. Chức năng Tự động Sửa chữa (Auto-Repair, không xóa dữ liệu người dùng)
    # ------------------------------------------------------------------
    def run_auto_repair(
        self,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> RepairReport:
        fixed: list[str] = []
        warnings: list[str] = []
        errors: list[str] = []
        checked = 0

        def _step(idx: int, total: int, msg: str) -> None:
            if on_progress:
                on_progress(idx, total, msg)

        total_steps = 10
        # 1. File lõi & run_hvsub.bat
        _step(1, total_steps, "Kiểm tra file cốt lõi và run_hvsub.bat...")
        checked += 1
        for rel in ("app.py", "run_hvsub.bat", "config/providers.json", "config/models.json", "config/version.json"):
            if not (self.root_dir / rel).is_file():
                errors.append(f"Thiếu file cốt lõi: {rel}")

        # 2. Thư mục dữ liệu (tạo nếu thiếu, không bao giờ xóa)
        _step(2, total_steps, "Kiểm tra cấu trúc thư mục dữ liệu & nhật ký...")
        checked += 1
        for d in (self.data_root / "data", self.hub.models_root, self.logs_dir, self.backups_dir):
            if not d.exists():
                d.mkdir(parents=True, exist_ok=True)
                fixed.append(f"Đã tạo lại thư mục thiếu: {d}")

        # 3. Môi trường ảo .venv & Python
        _step(3, total_steps, "Kiểm tra môi trường ảo .venv và Python...")
        checked += 1
        if not (self.root_dir / ".venv").is_dir():
            warnings.append("Không thấy thư mục .venv (đang chạy bằng Python hệ thống).")

        # 4. Thư viện Python thiếu -> cài bổ sung an toàn
        _step(4, total_steps, "Kiểm tra thư viện Python cốt lõi...")
        checked += 1
        if self.provider_setup is not None:
            missing_pkgs = self.provider_setup.find_missing_packages()
            if missing_pkgs:
                ok_inst, msg_inst = self.provider_setup.install_missing_components(missing_pkgs)
                if ok_inst:
                    fixed.append(f"Đã cài thư viện thiếu: {', '.join(missing_pkgs)}")
                else:
                    errors.append(msg_inst)

        # 5. FFmpeg & FFprobe
        _step(5, total_steps, "Kiểm tra FFmpeg và FFprobe...")
        checked += 1
        ff_ok, ff_ver, _ = self._detect_ffmpeg_version()
        if not ff_ok:
            errors.append("Không tìm thấy FFmpeg.")
        if not self.audio_engine._resolve_ffprobe():
            errors.append("Không tìm thấy FFprobe.")

        # 6. Kiểm tra AudioEngine.merge_segments_to_timeline
        _step(6, total_steps, "Kiểm tra AudioEngine.merge_segments_to_timeline...")
        checked += 1
        if not callable(getattr(self.audio_engine, "merge_segments_to_timeline", None)):
            errors.append("AudioEngine thiếu phương thức merge_segments_to_timeline!")

        # 7. Kiểm tra module Dịch thuật & Lồng tiếng AI
        _step(7, total_steps, "Kiểm tra module Dịch thuật & Lồng tiếng AI...")
        checked += 1
        for mod_name in ("core.translate_pipeline", "core.dubbing.engine", "ui.views.tts_view", "ui.views.connections_view"):
            if importlib.util.find_spec(mod_name) is None:
                errors.append(f"Không tìm thấy module: {mod_name}")

        # 8. Kiểm tra Ollama cổng 11434 (tự khởi động nếu đã cài)
        _step(8, total_steps, "Kiểm tra dịch vụ Ollama (cổng 11434)...")
        checked += 1
        if resolve_ollama_binary() is not None:
            if not is_ollama_reachable(timeout=1.0):
                ok_ol, msg_ol = ensure_ollama_running(timeout_s=8.0)
                if ok_ol:
                    fixed.append("Đã tự khởi động lại dịch vụ Ollama tại cổng 11434.")
                else:
                    warnings.append(msg_ol)
        else:
            warnings.append("Ollama chưa cài đặt trên máy (tùy chọn cho dịch offline).")

        # 9. Kiểm tra kết nối nhà cung cấp miễn phí / local
        _step(9, total_steps, "Kiểm tra kết nối nhà cung cấp...")
        checked += 1
        if self.provider_setup is not None and self.registry is not None:
            for spec in self.registry.list_specs(kind="translate"):
                if spec.implemented and spec.id not in PAID_PROVIDER_IDS and spec.auth_type == "none":
                    diag = self.provider_setup.check_single_provider(spec, auto_start_ollama=False)
                    if diag.badge_key == "error":
                        warnings.append(f"{spec.name}: {diag.message}")

        # 10. Ghi nhật ký kết quả sửa chữa (tuyệt đối không ghi API key/Cookie)
        _step(10, total_steps, "Ghi nhật ký kết quả sửa chữa...")
        checked += 1
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        log_file = self.logs_dir / "auto_repair.log"
        lines = [
            f"=== HVSub Auto-Repair [{_now_iso()}] ===",
            f"Đã kiểm tra: {checked} hạng mục",
            f"Đã sửa: {len(fixed)} | Cảnh báo: {len(warnings)} | Lỗi: {len(errors)}",
            *(f"  [FIXED] {x}" for x in fixed),
            *(f"  [WARN]  {x}" for x in warnings),
            *(f"  [ERROR] {x}" for x in errors),
            "",
        ]
        with log_file.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines))

        ok = len(errors) == 0
        summary = f"Kiểm tra {checked} mục · Sửa {len(fixed)} · Cảnh báo {len(warnings)} · Lỗi {len(errors)}"
        self.append_history("Tự động sửa chữa", "HVSub System", "Thành công" if ok else "Có lỗi", summary)
        return RepairReport(
            ok=ok,
            checked_count=checked,
            fixed_items=fixed,
            warnings=warnings,
            errors=errors,
            log_path=str(log_file),
        )
