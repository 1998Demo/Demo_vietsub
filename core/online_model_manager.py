from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.task_queue import TaskCancelledError, TaskControl


@dataclass
class RegistryModelItem:
    """Bản ghi chuẩn trong model_registry.json phân biệt rõ model / engine / library / api."""

    id: str
    name: str
    version: str
    developer: str
    category: str  # stt | translate | tts | audio_sep | diarization | ocr | system
    kind: str  # model | engine | library | api
    description: str
    source: str
    repo_id: str
    revision: str
    download_url: str
    size_mb: float
    min_ram_gb: float
    min_vram_gb: float
    device_support: str
    install_rel: str
    dependencies: list[str] = field(default_factory=list)
    sha256: str = ""
    license: str = ""
    vi_support: bool = True
    requires_access_token: bool = False


@dataclass
class OnlineModelStatus:
    item: RegistryModelItem
    installed: bool
    compatible: bool
    status_code: str  # ready | installed | not_installed | incompatible | token_required | corrupted
    status_label: str
    local_path: Path | None = None
    missing_deps: list[str] = field(default_factory=list)
    recommended: bool = False


@dataclass
class GitHubReleaseInfo:
    checked: bool
    has_update: bool
    current_version: str
    latest_version: str
    release_url: str = ""
    zip_download_url: str = ""
    changelog: str = ""
    message: str = ""


def check_internet_connectivity(timeout_sec: float = 4.0) -> bool:
    for url in ("https://huggingface.co", "https://api.github.com"):
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Demo98-VietSub/2.4"})
            with urllib.request.urlopen(req, timeout=timeout_sec):
                return True
        except Exception:
            continue
    return False


def check_github_release_update(repo: str, current_version: str, timeout_sec: float = 6.0) -> GitHubReleaseInfo:
    """Kiểm tra bản phát hành thật từ GitHub Releases API (không tạo URL giả, không chặn tải model)."""
    repo = (repo or "").strip()
    if not repo or "/" not in repo:
        return GitHubReleaseInfo(
            checked=False,
            has_update=False,
            current_version=current_version,
            latest_version=current_version,
            message="Chưa cấu hình kho phát hành GitHub Releases — vẫn tải/cập nhật model AI từ Hugging Face & GitHub bình thường.",
        )

    api_url = f"https://api.github.com/repos/{repo}/releases/latest"
    req = urllib.request.Request(
        api_url,
        headers={"Accept": "application/vnd.github+json", "User-Agent": "Demo98-VietSub/2.4"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        tag = str(data.get("tag_name") or current_version).lstrip("vV")
        html_url = str(data.get("html_url") or "")
        body = str(data.get("body") or "")
        zip_url = ""
        for asset in data.get("assets") or []:
            aname = str(asset.get("name") or "").lower()
            if aname.endswith(".zip"):
                zip_url = str(asset.get("browser_download_url") or "")
                break
        if not zip_url:
            zip_url = str(data.get("zipball_url") or "")

        def _ver_tuple(v: str) -> tuple[int, ...]:
            parts = []
            for p in v.split("."):
                num = "".join(ch for ch in p if ch.isdigit())
                parts.append(int(num) if num else 0)
            return tuple(parts)

        has_upd = _ver_tuple(tag) > _ver_tuple(current_version)
        msg = (
            f"Phát hiện phiên bản mới v{tag} trên GitHub Releases!"
            if has_upd
            else f"Bạn đang dùng phiên bản mới nhất (v{current_version})."
        )
        return GitHubReleaseInfo(True, has_upd, current_version, tag, html_url, zip_url, body, msg)
    except urllib.error.HTTPError as he:
        if he.code == 404:
            return GitHubReleaseInfo(
                checked=True,
                has_update=False,
                current_version=current_version,
                latest_version=current_version,
                message=f"Kho '{repo}' chưa phát hành bản Release chính thức trên GitHub — có thể cập nhật bằng ZIP cục bộ và tải model AI trực tuyến bình thường.",
            )
        return GitHubReleaseInfo(False, False, current_version, current_version, message=f"GitHub API trả mã {he.code}.")
    except Exception as exc:
        return GitHubReleaseInfo(False, False, current_version, current_version, message=f"Không thể kết nối GitHub Releases: {exc}")


def compute_file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            blk = fh.read(1048576)
            if not blk:
                break
            h.update(blk)
    return h.hexdigest()


class ResumableDownloadManager:
    """Trình tải trực tuyến hỗ trợ HTTP Range Resume, kiểm tra ổ đĩa trống, SHA-256, retry & cài đặt an toàn."""

    def __init__(self, models_root: Path, max_retries: int = 3) -> None:
        self.models_root = Path(models_root)
        self.models_root.mkdir(parents=True, exist_ok=True)
        self.staging_dir = self.models_root / ".downloads"
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self.max_retries = max(1, int(max_retries))

    def download_and_install(
        self,
        item: RegistryModelItem,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> Path:
        if not item.download_url:
            raise RuntimeError(f"'{item.name}' không có đường dẫn tải trực tiếp ({item.source}).")

        # Kiểm tra dung lượng ổ đĩa trống trước khi tải (dư tối thiểu 2x dung lượng tải cho giải nén an toàn)
        usage = shutil.disk_usage(str(self.models_root))
        need_bytes = int(max(50.0, item.size_mb * 2.0) * 1024 * 1024)
        if usage.free < need_bytes:
            raise RuntimeError(
                f"Ổ đĩa không đủ dung lượng trống (cần ~{need_bytes / (1024**3):.2f} GB, "
                f"còn trống {usage.free / (1024**3):.2f} GB)."
            )

        is_zip = item.download_url.lower().endswith(".zip")
        part_file = self.staging_dir / f"{item.id}{'.zip' if is_zip else ''}.part"
        done_file = self.staging_dir / f"{item.id}{'.zip' if is_zip else '.bin'}"

        last_err = ""
        for attempt in range(self.max_retries):
            if control is not None:
                control.check_point()
            try:
                self._download_with_resume(
                    url=item.download_url,
                    part_file=part_file,
                    label=item.name,
                    control=control,
                    on_progress=on_progress,
                )
                if done_file.exists():
                    done_file.unlink()
                part_file.replace(done_file)
                break
            except TaskCancelledError:
                raise
            except Exception as exc:
                last_err = str(exc)
                if attempt + 1 < self.max_retries:
                    if on_progress:
                        on_progress(0, 100, f"Mất kết nối, tự động thử lại ({attempt + 2}/{self.max_retries})...")
                    time.sleep(1.5 * (attempt + 1))
                else:
                    raise RuntimeError(f"Tải '{item.name}' thất bại sau {self.max_retries} lần thử: {last_err}")

        # Kiểm tra SHA256 nếu registry có khai báo
        if item.sha256:
            if on_progress:
                on_progress(95, 100, f"Đang kiểm tra toàn vẹn SHA-256 cho {item.name}...")
            actual = compute_file_sha256(done_file)
            if actual.lower() != item.sha256.lower():
                done_file.unlink(missing_ok=True)
                raise RuntimeError(f"Sai mã kiểm tra SHA-256 cho '{item.name}' — đã hủy cài đặt để bảo vệ hệ thống.")

        # Cài đặt an toàn (không ghi đè bản đang chạy khi giải nén chưa xong)
        target = self.models_root / item.install_rel if item.install_rel else (self.models_root / item.category / item.id)
        if is_zip:
            target_dir = target.parent if target.suffix else target
            tmp_extract = self.staging_dir / f"ext_{item.id}_{int(time.time())}"
            tmp_extract.mkdir(parents=True, exist_ok=True)
            try:
                if on_progress:
                    on_progress(97, 100, f"Đang giải nén {item.name}...")
                with zipfile.ZipFile(done_file, "r") as zf:
                    zf.extractall(tmp_extract)
                target_dir.mkdir(parents=True, exist_ok=True)
                for src in tmp_extract.rglob("*"):
                    if src.is_file():
                        rel = src.relative_to(tmp_extract)
                        dst = target_dir / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
            finally:
                shutil.rmtree(tmp_extract, ignore_errors=True)
                done_file.unlink(missing_ok=True)
            return target_dir

        # File đơn (.onnx / .bin / .json) -> swap atomic
        target_file = target if target.suffix else (target / Path(item.download_url).name)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        backup = target_file.with_suffix(target_file.suffix + ".bak")
        try:
            if target_file.exists():
                shutil.copy2(target_file, backup)
            shutil.move(str(done_file), str(target_file))
            if backup.exists():
                backup.unlink()
        except Exception:
            if backup.exists() and not target_file.exists():
                shutil.move(str(backup), str(target_file))
            raise
        if on_progress:
            on_progress(100, 100, f"Đã cài đặt thành công {item.name}.")
        return target_file

    def _download_with_resume(
        self,
        url: str,
        part_file: Path,
        label: str,
        control: TaskControl | None,
        on_progress: Callable[[int, int, str], None] | None,
    ) -> None:
        existing_bytes = part_file.stat().st_size if part_file.is_file() else 0
        headers = {"User-Agent": "Demo98-VietSub/2.4"}
        if existing_bytes > 0:
            headers["Range"] = f"bytes={existing_bytes}-"

        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=25) as resp:
            status = getattr(resp, "status", 200)
            if status == 206:
                mode = "ab"
                rem_len = int(resp.headers.get("Content-Length") or 0)
                total_bytes = existing_bytes + rem_len if rem_len > 0 else 0
            else:
                mode = "wb"
                existing_bytes = 0
                total_bytes = int(resp.headers.get("Content-Length") or 0)

            downloaded = existing_bytes
            t0 = time.monotonic()
            with part_file.open(mode) as fh:
                while True:
                    if control is not None:
                        control.check_point()
                    chunk = resp.read(262144)  # 256 KB
                    if not chunk:
                        break
                    fh.write(chunk)
                    downloaded += len(chunk)
                    elapsed = max(0.05, time.monotonic() - t0)
                    speed_mbs = ((downloaded - existing_bytes) / (1024 * 1024)) / elapsed
                    if total_bytes > 0:
                        pct = min(94, int(round((downloaded / total_bytes) * 94)))
                        rem_s = int(round((total_bytes - downloaded) / max(1.0, (downloaded - existing_bytes) / elapsed))) if downloaded > existing_bytes else 0
                        if on_progress:
                            on_progress(
                                pct,
                                100,
                                f"Đang tải {label}: {downloaded / (1024*1024):.1f}/{total_bytes / (1024*1024):.1f} MB "
                                f"· {speed_mbs:.2f} MB/s · Còn ~{rem_s}s",
                            )


class OnlineModelManager:
    """Quản lý tập trung kho Model AI trực tuyến (model_registry.json), đề xuất phần cứng & xác minh cài đặt."""

    def __init__(self, models_root: Path, registry_path: Path | None = None) -> None:
        self.models_root = Path(models_root)
        self.registry_path = Path(registry_path or Path("config/model_registry.json"))
        self.downloader = ResumableDownloadManager(self.models_root)
        self.items: list[RegistryModelItem] = []
        self.reload()

    def reload(self) -> None:
        self.items = []
        if not self.registry_path.is_file():
            return
        raw = json.loads(self.registry_path.read_text(encoding="utf-8"))
        for d in raw.get("models") or []:
            self.items.append(
                RegistryModelItem(
                    id=str(d["id"]),
                    name=str(d["name"]),
                    version=str(d.get("version", "1.0")),
                    developer=str(d.get("developer", "")),
                    category=str(d.get("category", "other")),
                    kind=str(d.get("kind", "model")),
                    description=str(d.get("description", "")),
                    source=str(d.get("source", "")),
                    repo_id=str(d.get("repo_id", "")),
                    revision=str(d.get("revision", "main")),
                    download_url=str(d.get("download_url", "")),
                    size_mb=float(d.get("size_mb", 0.0) or 0.0),
                    min_ram_gb=float(d.get("min_ram_gb", 0.0) or 0.0),
                    min_vram_gb=float(d.get("min_vram_gb", 0.0) or 0.0),
                    device_support=str(d.get("device_support", "CPU")),
                    install_rel=str(d.get("install_rel", "")),
                    dependencies=list(d.get("dependencies") or []),
                    sha256=str(d.get("sha256", "")),
                    license=str(d.get("license", "")),
                    vi_support=bool(d.get("vi_support", True)),
                    requires_access_token=bool(d.get("requires_access_token", False)),
                )
            )

    def _missing_deps(self, item: RegistryModelItem) -> list[str]:
        miss: list[str] = []
        for dep in item.dependencies:
            if dep == "ollama":
                if shutil.which("ollama") is None:
                    miss.append("ollama")
            elif importlib.util.find_spec(dep.split(".")[0]) is None:
                miss.append(dep)
        return miss

    def _resolve_installed_path(self, item: RegistryModelItem) -> Path | None:
        if item.kind == "engine" and item.id == "sys-ffmpeg":
            ff = shutil.which("ffmpeg")
            return Path(ff) if ff else None
        if item.kind == "library":
            return Path("installed") if not self._missing_deps(item) else None
        if not item.install_rel:
            return None
        p = self.models_root / item.install_rel
        if p.is_file() and p.stat().st_size > 128:
            return p
        if p.is_dir() and any(f.is_file() and f.stat().st_size > 128 for f in p.rglob("*")):
            return p
        return None

    def list_statuses(self, vram_gb: float = 0.0, ram_gb: float = 8.0, profile_mode: str = "balanced") -> list[OnlineModelStatus]:
        out: list[OnlineModelStatus] = []
        for it in self.items:
            local_p = self._resolve_installed_path(it)
            miss_deps = self._missing_deps(it)
            installed = local_p is not None
            compatible = len(miss_deps) == 0

            # Đề xuất thông minh dựa trên phần cứng thực tế (KHÔNG hardcode tên GPU nào!)
            rec = False
            if compatible and not it.requires_access_token and it.kind == "model":
                if profile_mode == "eco" and it.min_vram_gb <= 2.0:
                    rec = True
                elif profile_mode == "balanced" and (it.min_vram_gb <= max(2.5, vram_gb * 0.85)) and it.min_ram_gb <= ram_gb:
                    rec = it.id in ("whisper-large-v3-turbo", "silero-vad-onnx", "uvr-mdx-inst-hq3", "uvr-kim-vocal-2", "pyannote-seg3-onnx", "campp-speaker-onnx", "rapidocr-multilingual", "piper-tts-vi")
                elif profile_mode == "quality" and (it.min_vram_gb <= max(4.0, vram_gb)) and it.min_ram_gb <= ram_gb:
                    rec = True

            if it.requires_access_token and not installed:
                code, lbl = "token_required", "Cần HF Token / Quyền truy cập"
            elif installed and compatible:
                code, lbl = "ready", "Sẵn sàng"
            elif installed and not compatible:
                code, lbl = "incompatible", f"Đã tải · Thiếu {', '.join(miss_deps)}"
            elif not compatible:
                code, lbl = "incompatible", f"Chưa tương thích (thiếu {', '.join(miss_deps)})"
            else:
                code, lbl = "not_installed", "Chưa cài đặt"

            out.append(OnlineModelStatus(it, installed, compatible, code, lbl, local_p, miss_deps, rec))
        return out

    def verify_model_integrity(self, item: RegistryModelItem) -> tuple[bool, str]:
        """Kiểm tra file tồn tại, không rỗng, SHA256 và chạy khởi tạo inference tối thiểu cho ONNX."""
        lp = self._resolve_installed_path(item)
        if lp is None:
            return False, f"Model '{item.name}' chưa được cài đặt."
        if lp.is_file():
            if item.sha256:
                if compute_file_sha256(lp).lower() != item.sha256.lower():
                    return False, "File bị hỏng hoặc sai mã SHA-256."
            if lp.suffix.lower() == ".onnx" and importlib.util.find_spec("onnxruntime") is not None:
                try:
                    import onnxruntime as ort

                    sess = ort.InferenceSession(str(lp), providers=["CPUExecutionProvider"])
                    ins = [i.name for i in sess.get_inputs()]
                    del sess
                    return True, f"Khởi tạo ONNX thành công (inputs={ins})."
                except Exception as exc:
                    return False, f"File ONNX bị hỏng, không thể load inference: {exc}"
        return True, f"Hợp lệ tại {lp}."

    def uninstall_model(self, item: RegistryModelItem) -> tuple[bool, str]:
        if item.kind in ("engine", "library") or not item.install_rel:
            return False, "Không hỗ trợ gỡ thành phần hệ thống từ nút này."
        target = self.models_root / item.install_rel
        if target.is_file():
            target.unlink(missing_ok=True)
            return True, f"Đã gỡ cài đặt {item.name}."
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
            return True, f"Đã gỡ cài đặt thư mục {item.name}."
        return False, "Model chưa được cài đặt trên đĩa."
