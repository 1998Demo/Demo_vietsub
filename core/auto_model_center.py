from __future__ import annotations

import datetime
import hashlib
import importlib.util
import json
import re
import shutil
import ssl
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.model_validator import ModelValidator, infer_whisper_official_spec, resolve_hf_snapshot_dir
from core.online_model_manager import check_internet_connectivity
from core.task_queue import TaskCancelledError, TaskControl

# ==============================================================================
# 10 TRẠNG THÁI CHUẨN CỦA MODEL AI
# ==============================================================================
MODEL_STATE_META: dict[str, tuple[str, str, str]] = {
    # code: (Nhãn hiển thị, Màu hex, Nhãn nút chính)
    "not_installed": ("Chưa cài đặt", "#A0A6B8", "Tải xuống"),
    "connecting": ("Đang kết nối...", "#459BFF", "Đang kết nối"),
    "downloading": ("Đang tải...", "#459BFF", "Đang tải"),
    "installing": ("Đang cài đặt...", "#A78BFA", "Đang cài đặt"),
    "verifying": ("Đang xác minh...", "#A78BFA", "Đang xác minh"),
    "ready": ("Sẵn sàng", "#25D695", "Sử dụng"),
    "update_available": ("Có phiên bản mới", "#FFB547", "Cập nhật"),
    "failed": ("Tải thất bại", "#FF003C", "Thử lại"),
    "auth_required": ("Thiếu quyền truy cập", "#FFB547", "Xác thực"),
    "unverified_source": ("Nguồn chưa xác minh", "#6B7280", "Chưa hỗ trợ"),
}

_TOKEN_RE = re.compile(r"(hf_[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9]{10,})")


def _redact_secrets(text: str) -> str:
    return _TOKEN_RE.sub("[REDACTED_TOKEN]", str(text or ""))


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ssl_context() -> ssl.SSLContext:
    # Luôn bật xác minh chứng chỉ SSL mặc định của hệ thống — KHÔNG tắt SSL!
    return ssl.create_default_context()


@dataclass
class AutoModelEntry:
    id: str
    name: str
    developer: str
    category: str  # stt | translate | audio_sep | tts | ocr | diarization | system
    kind: str  # model | engine | library | api
    source: str
    repo_id: str
    revision: str
    version: str
    download_url: str
    download_method: str  # http | hf_files | ollama_pull | gated_hf | unverified | external
    backend: str
    size_mb: float
    min_ram_gb: float
    min_vram_gb: float
    model_format: str
    quantization: str
    install_rel: str
    files: list[str] = field(default_factory=list)
    config_files: list[str] = field(default_factory=list)
    dependencies: list[str] = field(default_factory=list)
    sha256: str = ""
    license: str = ""
    description: str = ""
    ollama_tag: str = ""
    requires_access_token: bool = False
    state: str = "not_installed"
    installed_revision: str = ""
    local_path: str = ""
    actual_size_bytes: int = 0
    error_message: str = ""


@dataclass
class DownloadProgressEvent:
    model_id: str
    model_name: str
    state: str  # connecting | downloading | installing | verifying | ready | failed
    percent: float
    downloaded_bytes: int
    total_bytes: int
    speed_mbps: float
    eta_seconds: float
    message: str


@dataclass
class ModelInstallResult:
    ok: bool
    model_id: str
    state: str
    local_path: str = ""
    installed_bytes: int = 0
    verified: bool = False
    missing_deps: list[str] = field(default_factory=list)
    message: str = ""


@dataclass
class RecommendedModelPack:
    id: str
    name: str
    subtitle: str
    model_ids: list[str]
    recommended_for_current_hw: bool = False
    est_total_mb: float = 0.0
    missing_model_ids: list[str] = field(default_factory=list)


# Mapping Ollama tag thực tế cho các model dịch Offline trong model_registry.json
_OLLAMA_TAGS: dict[str, str] = {
    "qwen2.5-3b-q4": "qwen2.5:3b",
    "qwen2.5-7b-instruct": "qwen2.5:7b",
    "gemma2-2b-q4": "gemma2:2b",
    "llama3.2-3b-q4": "llama3.2:3b",
    "deepseek-r1-7b-q4": "deepseek-r1:7b",
}

# Các file config đi kèm bắt buộc cho Faster-Whisper từ Hugging Face
_WHISPER_CONFIG_FILES = ["config.json", "tokenizer.json", "vocabulary.txt"]


class AutoModelCenter:
    """Hệ thống tải, cài đặt, xác minh, cập nhật & quản lý hàng đợi Model AI 1 chạm ngay trong Demo98 VietSub."""

    def __init__(
        self,
        models_root: Path | None = None,
        config_dir: Path | None = None,
        data_dir: Path | None = None,
        logs_dir: Path | None = None,
    ) -> None:
        self.models_root = Path(models_root or "models")
        self.config_dir = Path(config_dir or "config")
        self.data_dir = Path(data_dir or "data")
        self.logs_dir = Path(logs_dir or "logs")

        self.models_root.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

        self.staging_dir = self.models_root / ".downloads"
        self.staging_dir.mkdir(parents=True, exist_ok=True)

        self.registry_path = self.config_dir / "model_registry.json"
        self.sources_path = self.config_dir / "model_sources.json"
        self.deps_path = self.config_dir / "model_dependencies.json"
        self.installed_path = self.data_dir / "installed_models.json"
        self.history_path = self.data_dir / "download_history.json"
        self.queue_path = self.data_dir / "download_queue.json"

        self._sources: dict[str, Any] = self._load_json(self.sources_path, {})
        self._deps_cfg: dict[str, Any] = self._load_json(self.deps_path, {})
        self._installed: dict[str, dict[str, Any]] = self._load_json(self.installed_path, {})

    # ------------------------------------------------------------------
    # Đọc / ghi JSON & Nhật ký có cấu trúc (4 file log riêng, ẩn Token)
    # ------------------------------------------------------------------
    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        try:
            if path.exists():
                return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
        return default

    @staticmethod
    def _save_json(path: Path, data: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    def _write_log(self, log_name: str, message: str) -> None:
        try:
            fp = self.logs_dir / log_name
            line = f"[{_utc_now()}] {_redact_secrets(message)}\n"
            with fp.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except Exception:
            pass

    def append_history(self, action: str, model_id: str, model_name: str, status: str, detail: str) -> None:
        hist = self._load_json(self.history_path, [])
        if not isinstance(hist, list):
            hist = []
        hist.insert(
            0,
            {
                "timestamp": _utc_now(),
                "action": action,
                "model_id": model_id,
                "model_name": model_name,
                "status": status,
                "detail": _redact_secrets(detail),
            },
        )
        self._save_json(self.history_path, hist[:200])

    def load_history(self) -> list[dict[str, Any]]:
        hist = self._load_json(self.history_path, [])
        return hist if isinstance(hist, list) else []

    def clear_history(self) -> None:
        self._save_json(self.history_path, [])

    # ------------------------------------------------------------------
    # Hàng đợi tải bền vững (khôi phục sau khi mở lại tool)
    # ------------------------------------------------------------------
    def load_pending_queue(self) -> list[str]:
        q = self._load_json(self.queue_path, [])
        return [str(x) for x in q] if isinstance(q, list) else []

    def save_pending_queue(self, model_ids: list[str]) -> None:
        dedup: list[str] = []
        for mid in model_ids:
            if mid not in dedup:
                dedup.append(mid)
        self._save_json(self.queue_path, dedup)

    # ------------------------------------------------------------------
    # Nạp toàn bộ danh mục Model AI thống nhất (5 nhóm)
    # ------------------------------------------------------------------
    def list_models(self) -> list[AutoModelEntry]:
        raw = self._load_json(self.registry_path, {})
        items = raw.get("models", []) if isinstance(raw, dict) else []
        self._installed = self._load_json(self.installed_path, {})
        ollama_installed = self._list_ollama_tags_fast()

        entries: list[AutoModelEntry] = []
        for m in items:
            mid = str(m.get("id") or "")
            if not mid:
                continue
            kind = str(m.get("kind") or "model")
            url = str(m.get("download_url") or "")
            repo_id = str(m.get("repo_id") or "")
            req_token = bool(m.get("requires_access_token", False))
            otag = str(m.get("ollama_tag") or _OLLAMA_TAGS.get(mid, ""))

            # Xác định phương thức tải chuẩn
            if req_token:
                method = "gated_hf"
            elif otag:
                method = "ollama_pull"
            elif url and url.startswith(("https://", "http://")):
                if "faster-whisper" in repo_id.lower() and url.endswith("/model.bin"):
                    method = "hf_files"
                else:
                    method = "http"
            elif kind in ("engine", "library", "api"):
                method = "external"
            else:
                method = "unverified"

            install_rel = str(m.get("install_rel") or "")
            local_p = (self.models_root / install_rel) if install_rel else None
            if method == "hf_files":
                _, wspec = infer_whisper_official_spec(mid)
                cfg_files = [
                    f
                    for f in (list(wspec.get("required_files") or []) + list(wspec.get("optional_files") or []))
                    if f != "model.bin"
                ]
            else:
                cfg_files = []

            # Xác định trạng thái cài đặt thực tế
            inst_meta = self._installed.get(mid, {})
            is_installed = False
            actual_bytes = 0
            resolved_path = ""

            if method == "ollama_pull":
                if otag in ollama_installed or (otag + ":latest") in ollama_installed:
                    is_installed = True
                    resolved_path = f"ollama://{otag}"
                    actual_bytes = int(float(m.get("size_mb", 0)) * 1024 * 1024)
            elif local_p is not None and local_p.exists():
                if local_p.is_file() and local_p.stat().st_size > 1024:
                    is_installed = True
                    actual_bytes = local_p.stat().st_size
                    resolved_path = str(local_p)
                elif local_p.is_dir():
                    files_in = [f for f in local_p.rglob("*") if f.is_file() and f.stat().st_size > 256]
                    if files_in:
                        is_installed = True
                        actual_bytes = sum(f.stat().st_size for f in files_in)
                        resolved_path = str(local_p)

            if is_installed:
                state = "ready"
            elif method == "gated_hf":
                state = "auth_required"
            elif method == "unverified":
                state = "unverified_source"
            else:
                state = "not_installed"

            fmt = "GGUF/Ollama" if method == "ollama_pull" else (
                "ONNX" if (".onnx" in url.lower() or "onnx" in mid.lower()) else (
                    "CTranslate2" if "whisper" in mid.lower() else "PyTorch/Checkpoint"
                )
            )
            quant = "Q4_K_M" if ("q4" in mid.lower() or method == "ollama_pull") else ("INT8/FP16" if "whisper" in mid.lower() else "FP16/FP32")
            backend = "ollama" if method == "ollama_pull" else (
                "faster_whisper" if "whisper" in mid.lower() else (
                    "uvr_onnx" if ".onnx" in url.lower() else (
                        str((m.get("dependencies") or ["auto"])[0])
                    )
                )
            )

            entries.append(
                AutoModelEntry(
                    id=mid,
                    name=str(m.get("name") or mid),
                    developer=str(m.get("developer") or "Community"),
                    category=str(m.get("category") or "stt"),
                    kind=kind,
                    source=str(m.get("source") or "Hugging Face"),
                    repo_id=repo_id,
                    revision=str(m.get("revision") or "main"),
                    version=str(m.get("version") or "1.0"),
                    download_url=url,
                    download_method=method,
                    backend=backend,
                    size_mb=float(m.get("size_mb") or 0.0),
                    min_ram_gb=float(m.get("min_ram_gb") or 0.0),
                    min_vram_gb=float(m.get("min_vram_gb") or 0.0),
                    model_format=fmt,
                    quantization=quant,
                    install_rel=install_rel,
                    files=[Path(url).name] if url else [],
                    config_files=cfg_files,
                    dependencies=list(m.get("dependencies") or []),
                    sha256=str(m.get("sha256") or ""),
                    license=str(m.get("license") or ""),
                    description=str(m.get("description") or ""),
                    ollama_tag=otag,
                    requires_access_token=req_token,
                    state=state,
                    installed_revision=str(inst_meta.get("revision") or ""),
                    local_path=resolved_path,
                    actual_size_bytes=actual_bytes,
                )
            )
        return entries

    def get_model(self, model_id: str) -> AutoModelEntry | None:
        for m in self.list_models():
            if m.id == model_id:
                return m
        return None

    def _list_ollama_tags_fast(self) -> set[str]:
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {str(m.get("name") or "") for m in (data.get("models") or [])}
        except Exception:
            return set()

    def check_dependencies(self, entry: AutoModelEntry) -> list[str]:
        missing: list[str] = []
        if entry.download_method == "ollama_pull":
            if not shutil.which("ollama"):
                missing.append("ollama")
            return missing
        for dep in entry.dependencies:
            mod_name = dep.replace("-", "_")
            if mod_name in ("ffmpeg", "ffprobe", "ollama"):
                if not shutil.which(mod_name):
                    missing.append(dep)
            elif importlib.util.find_spec(mod_name) is None:
                missing.append(dep)
        return missing

    # ------------------------------------------------------------------
    # QUY TRÌNH TẢI XUỐNG & CÀI ĐẶT 16 BƯỚC TỰ ĐỘNG 1 CHẠM
    # ------------------------------------------------------------------
    def install_model(
        self,
        model_id: str,
        *,
        hf_token: str = "",
        force_update: bool = False,
        control: TaskControl | None = None,
        on_progress: Callable[[DownloadProgressEvent], None] | None = None,
    ) -> ModelInstallResult:
        entry = self.get_model(model_id)
        if entry is None:
            return ModelInstallResult(False, model_id, "failed", message=f"Không tìm thấy model '{model_id}' trong registry.")

        def _emit(state: str, pct: float, dl: int, tot: int, spd: float, eta: float, msg: str) -> None:
            if on_progress is not None:
                on_progress(DownloadProgressEvent(entry.id, entry.name, state, pct, dl, tot, spd, eta, msg))

        self._write_log("model_download.log", f"START install_model id={entry.id} method={entry.download_method} force={force_update}")
        _emit("connecting", 2.0, 0, int(entry.size_mb * 1024 * 1024), 0.0, 0.0, "Bước 1/16: Đang kiểm tra kết nối Internet...")

        # Bước 1: Kiểm tra nguồn & Internet
        if entry.download_method == "unverified":
            msg = f"'{entry.name}' chưa có nguồn tải chính thức được xác minh — đã chặn tải để bảo vệ hệ thống."
            self._write_log("model_error.log", msg)
            return ModelInstallResult(False, entry.id, "unverified_source", message=msg)

        if entry.download_method == "gated_hf" and not hf_token.strip():
            msg = f"'{entry.name}' yêu cầu Hugging Face Access Token (chấp nhận giấy phép trên {entry.repo_id})."
            return ModelInstallResult(False, entry.id, "auth_required", message=msg)

        if entry.download_method != "ollama_pull" and not check_internet_connectivity(timeout_sec=5.0):
            msg = "Không có kết nối Internet đến Hugging Face / GitHub. Vui lòng kiểm tra mạng và thử lại."
            self._write_log("model_error.log", f"{entry.id}: {msg}")
            _emit("failed", 0.0, 0, 0, 0.0, 0.0, msg)
            return ModelInstallResult(False, entry.id, "failed", message=msg)

        # Bước 4: Kiểm tra file đã tồn tại & hợp lệ (bỏ qua tải lại nếu không ép cập nhật)
        if not force_update and entry.state == "ready" and entry.local_path:
            ok_v, v_msg = self.verify_model(entry)
            if ok_v:
                _emit("ready", 100.0, entry.actual_size_bytes, entry.actual_size_bytes, 0.0, 0.0, "Model đã cài đặt và hợp lệ.")
                return ModelInstallResult(True, entry.id, "ready", entry.local_path, entry.actual_size_bytes, True, [], v_msg)

        # Bước 5: Kiểm tra dung lượng ổ cứng trống
        usage = shutil.disk_usage(str(self.models_root))
        need_bytes = int(max(30.0, entry.size_mb * 1.5) * 1024 * 1024)
        if usage.free < need_bytes:
            msg = f"Không đủ dung lượng ổ cứng trống (cần ~{need_bytes / (1024**3):.2f} GB, còn {usage.free / (1024**3):.2f} GB)."
            self._write_log("model_error.log", f"{entry.id}: {msg}")
            _emit("failed", 0.0, 0, need_bytes, 0.0, 0.0, msg)
            return ModelInstallResult(False, entry.id, "failed", message=msg)

        # Bước 6: Kiểm tra thành phần phụ thuộc
        missing_deps = self.check_dependencies(entry)

        # Bước 7–11: Tải xuống & cài đặt an toàn theo phương thức nguồn
        try:
            if entry.download_method == "ollama_pull":
                installed_path, total_bytes = self._install_via_ollama(entry, control, _emit)
            else:
                installed_path, total_bytes = self._install_via_http(entry, hf_token, control, _emit)
        except TaskCancelledError:
            msg = f"Đã hủy tải '{entry.name}' (tiến trình tải dở được giữ lại để tiếp tục sau)."
            self._write_log("model_download.log", msg)
            _emit("failed", 0.0, 0, 0, 0.0, 0.0, msg)
            return ModelInstallResult(False, entry.id, "not_installed", message=msg)
        except Exception as exc:
            msg = self._friendly_http_error(entry.name, exc)
            self._write_log("model_error.log", f"{entry.id}: {msg}")
            self.append_history("Tải thất bại", entry.id, entry.name, "Lỗi", msg)
            _emit("failed", 0.0, 0, 0, 0.0, 0.0, msg)
            return ModelInstallResult(False, entry.id, "failed", message=msg)

        # Bước 12–13: Xác minh toàn vẹn & khởi tạo thử model
        _emit("verifying", 94.0, total_bytes, total_bytes, 0.0, 0.0, f"Đang xác minh toàn vẹn & load thử {entry.name}...")
        entry.local_path = installed_path
        entry.actual_size_bytes = total_bytes
        ok_v, v_msg = self.verify_model(entry)
        if not ok_v:
            self._write_log("model_error.log", f"VERIFY FAILED {entry.id}: {v_msg}")
            self.append_history("Xác minh lỗi", entry.id, entry.name, "Lỗi", v_msg)
            _emit("failed", 0.0, total_bytes, total_bytes, 0.0, 0.0, v_msg)
            return ModelInstallResult(False, entry.id, "failed", installed_path, total_bytes, False, missing_deps, v_msg)

        # Bước 14–16: Đăng ký vào installed_models.json & download_history.json
        self._installed = self._load_json(self.installed_path, {})
        self._installed[entry.id] = {
            "id": entry.id,
            "name": entry.name,
            "version": entry.version,
            "revision": entry.revision,
            "local_path": installed_path,
            "size_bytes": total_bytes,
            "verified": True,
            "installed_at": _utc_now(),
        }
        self._save_json(self.installed_path, self._installed)
        self._write_log("model_install.log", f"SUCCESS id={entry.id} path={installed_path} bytes={total_bytes}")
        self.append_history("Cài đặt model", entry.id, entry.name, "Thành công", f"{v_msg} ({total_bytes / (1024*1024):.1f} MB)")

        done_msg = f"Đã cài đặt & xác minh thành công {entry.name}!"
        if missing_deps:
            done_msg += f" (Lưu ý cần cài thêm thư viện: {', '.join(missing_deps)})"
        _emit("ready", 100.0, total_bytes, total_bytes, 0.0, 0.0, done_msg)
        return ModelInstallResult(True, entry.id, "ready", installed_path, total_bytes, True, missing_deps, done_msg)

    def _install_via_ollama(
        self,
        entry: AutoModelEntry,
        control: TaskControl | None,
        emit: Callable[[str, float, int, int, float, float, str], None],
    ) -> tuple[str, int]:
        tag = entry.ollama_tag
        if not tag:
            raise RuntimeError("Thiếu Ollama tag cho model này.")
        payload = json.dumps({"name": tag, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            "http://127.0.0.1:11434/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        last_bytes = 0
        total_bytes = int(entry.size_mb * 1024 * 1024)
        emit("downloading", 3.0, 0, total_bytes, 0.0, 0.0, f"Đang kéo model {tag} từ Ollama Library...")
        with urllib.request.urlopen(req, timeout=45) as resp:
            for raw_line in resp:
                if control is not None:
                    control.check_point()
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except Exception:
                    continue
                if ev.get("error"):
                    raise RuntimeError(str(ev["error"]))
                tot = int(ev.get("total") or total_bytes)
                comp = int(ev.get("completed") or last_bytes)
                last_bytes = comp
                total_bytes = max(tot, comp)
                elapsed = max(0.1, time.monotonic() - t0)
                spd = (comp / (1024 * 1024)) / elapsed
                eta = ((total_bytes - comp) / (spd * 1024 * 1024)) if spd > 0.01 and total_bytes > comp else 0.0
                pct = min(92.0, (comp / total_bytes * 92.0)) if total_bytes > 0 else 10.0
                st_txt = str(ev.get("status") or "Đang tải...")
                emit("downloading", pct, comp, total_bytes, spd, eta, f"Ollama ({tag}): {st_txt}")
        return f"ollama://{tag}", max(last_bytes, total_bytes)

    def _install_via_http(
        self,
        entry: AutoModelEntry,
        hf_token: str,
        control: TaskControl | None,
        emit: Callable[[str, float, int, int, float, float, str], None],
    ) -> tuple[str, int]:
        url = entry.download_url
        if not url:
            raise RuntimeError(f"Model '{entry.name}' không có URL tải trực tiếp.")

        is_zip = url.lower().endswith(".zip")
        part_file = self.staging_dir / f"{entry.id}{'.zip' if is_zip else ''}.part"
        done_file = self.staging_dir / f"{entry.id}{'.zip' if is_zip else '.bin'}"

        headers = {"User-Agent": "Demo98-VietSub/2.4"}
        if hf_token.strip():
            headers["Authorization"] = f"Bearer {hf_token.strip()}"

        # Tải với HTTP Range Resume (hỗ trợ tiếp tục sau mất mạng / tạm dừng)
        existing = part_file.stat().st_size if part_file.exists() else 0
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"

        req = urllib.request.Request(url, headers=headers)
        t0 = time.monotonic()
        downloaded = existing
        total = int(entry.size_mb * 1024 * 1024)
        try:
            resp_ctx = urllib.request.urlopen(req, timeout=30, context=_ssl_context())
        except urllib.error.HTTPError as he:
            if he.code == 416 and part_file.exists() and existing > 0:
                resp_ctx = None
            else:
                raise

        if resp_ctx is not None:
            with resp_ctx as resp:
                status = getattr(resp, "status", 200)
                clen = int(resp.headers.get("Content-Length") or 0)
                if status == 206:
                    total = existing + clen
                    mode = "ab"
                    downloaded = existing
                else:
                    total = clen if clen > 0 else int(entry.size_mb * 1024 * 1024)
                    mode = "wb"
                    downloaded = 0

                with part_file.open(mode) as out_fh:
                    last_emit = 0.0
                    while True:
                        if control is not None:
                            control.check_point()
                        chunk = resp.read(262144)
                        if not chunk:
                            break
                        out_fh.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.12:
                            elapsed = max(0.05, now - t0)
                            spd = ((downloaded - (existing if status == 206 else 0)) / (1024 * 1024)) / elapsed
                            eta = ((total - downloaded) / (spd * 1024 * 1024)) if spd > 0.01 and total > downloaded else 0.0
                            pct = min(88.0, (downloaded / total * 88.0)) if total > 0 else 15.0
                            emit(
                                "downloading",
                                pct,
                                downloaded,
                                total,
                                spd,
                                eta,
                                f"Đang tải {entry.name}: {downloaded / (1024*1024):.1f} / {total / (1024*1024):.1f} MB ({spd:.1f} MB/s)",
                            )
                            last_emit = now

        if done_file.exists():
            done_file.unlink()
        part_file.replace(done_file)

        # Kiểm tra SHA-256 nếu có
        if entry.sha256:
            emit("verifying", 89.0, downloaded, max(downloaded, total), 0.0, 0.0, "Đang kiểm tra checksum SHA-256...")
            h = hashlib.sha256()
            with done_file.open("rb") as fh:
                for blk in iter(lambda: fh.read(1048576), b""):
                    h.update(blk)
            if h.hexdigest().lower() != entry.sha256.lower():
                done_file.unlink(missing_ok=True)
                raise RuntimeError("Sai mã kiểm tra SHA-256 — file tải về có thể bị hỏng.")

        # Cài đặt an toàn (tải vào thư mục tạm rồi mới thay thế, giữ .bak để khôi phục)
        emit("installing", 91.0, downloaded, max(downloaded, total), 0.0, 0.0, f"Đang cài đặt {entry.name}...")
        target = (self.models_root / entry.install_rel) if entry.install_rel else (self.models_root / entry.category / entry.id)

        if is_zip:
            target_dir = target.parent if target.suffix else target
            tmp_ext = self.staging_dir / f"ext_{entry.id}_{int(time.time())}"
            tmp_ext.mkdir(parents=True, exist_ok=True)
            try:
                with zipfile.ZipFile(done_file, "r") as zf:
                    zf.extractall(tmp_ext)
                target_dir.mkdir(parents=True, exist_ok=True)
                for src in tmp_ext.rglob("*"):
                    if src.is_file():
                        rel = src.relative_to(tmp_ext)
                        dst = target_dir / rel
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
            finally:
                shutil.rmtree(tmp_ext, ignore_errors=True)
                done_file.unlink(missing_ok=True)
            total_sz = sum(f.stat().st_size for f in target_dir.rglob("*") if f.is_file())
            return str(target_dir), total_sz

        # File đơn hoặc Faster-Whisper (tải thêm config.json, tokenizer.json, vocabulary.txt)
        target_file = target if target.suffix else (target / Path(url).name)
        target_file.parent.mkdir(parents=True, exist_ok=True)
        if target_file.exists():
            shutil.copy2(target_file, target_file.with_suffix(target_file.suffix + ".bak"))
        shutil.move(str(done_file), str(target_file))

        if entry.config_files and entry.repo_id:
            for cf in entry.config_files:
                cf_url = f"https://huggingface.co/{entry.repo_id}/resolve/{entry.revision}/{cf}"
                cf_dst = target_file.parent / cf
                if not cf_dst.exists():
                    try:
                        c_req = urllib.request.Request(cf_url, headers={"User-Agent": "Demo98-VietSub/2.4"})
                        with urllib.request.urlopen(c_req, timeout=15, context=_ssl_context()) as c_resp:
                            cf_dst.write_bytes(c_resp.read())
                    except Exception:
                        pass

        final_path = str(target_file.parent if entry.config_files else target_file)
        total_sz = (
            sum(f.stat().st_size for f in target_file.parent.rglob("*") if f.is_file())
            if entry.config_files
            else target_file.stat().st_size
        )
        return final_path, total_sz

    # ------------------------------------------------------------------
    # XÁC MINH THỰC TẾ & LOAD THỬ MODEL (KHÔNG BÁO THÀNH CÔNG GIẢ!)
    # ------------------------------------------------------------------
    def verify_model(self, entry: AutoModelEntry) -> tuple[bool, str]:
        if entry.download_method == "ollama_pull":
            tags = self._list_ollama_tags_fast()
            if entry.ollama_tag in tags or (entry.ollama_tag + ":latest") in tags:
                return True, f"Ollama đã xác nhận model {entry.ollama_tag} sẵn sàng."
            return False, f"Ollama chưa nhận diện được tag {entry.ollama_tag}."

        p = Path(entry.local_path) if entry.local_path else (self.models_root / entry.install_rel)
        if not p.exists():
            return False, "Không tìm thấy tệp model sau khi cài đặt."

        files = [p] if p.is_file() else [f for f in p.rglob("*") if f.is_file() and f.stat().st_size > 0]
        if not files:
            return False, "Thư mục model rỗng."

        # Kiểm định chuẩn CTranslate2 Faster-Whisper (bắt buộc đủ model.bin + config.json + tokenizer.json + vocabulary)
        if entry.backend == "faster_whisper" or "whisper" in entry.id.lower():
            rep = ModelValidator(logs_dir=self.logs_dir).validate_whisper_dir(p)
            if not rep.valid:
                return False, rep.reason
            return True, f"Đã xác minh đủ trọng số & từ vựng Whisper ({rep.model_name})."

        # Kiểm tra JSON cấu hình nếu có
        for jf in files:
            if jf.suffix.lower() == ".json":
                try:
                    json.loads(jf.read_text(encoding="utf-8"))
                except Exception as exc:
                    return False, f"File cấu hình {jf.name} bị lỗi JSON: {exc}"

        # Thử khởi tạo ONNX Runtime Session nếu là model .onnx
        onnx_files = [f for f in files if f.suffix.lower() == ".onnx"]
        if onnx_files and importlib.util.find_spec("onnxruntime") is not None:
            try:
                import onnxruntime as ort

                sess = ort.InferenceSession(str(onnx_files[0]), providers=["CPUExecutionProvider"])
                ins = [i.name for i in sess.get_inputs()]
                return True, f"ONNX Runtime load thử thành công ({onnx_files[0].name}, inputs={len(ins)})."
            except Exception as exc:
                return False, f"File ONNX bị lỗi không thể khởi tạo: {exc}"

        return True, f"Đã xác minh {len(files)} tệp hợp lệ."

    # ------------------------------------------------------------------
    # KIỂM TRA CẬP NHẬT MODEL TỪ NGUỒN CHÍNH THỨC (KHÔNG MỞ TRÌNH DUYỆT)
    # ------------------------------------------------------------------
    def check_model_updates(self) -> list[dict[str, Any]]:
        updates: list[dict[str, Any]] = []
        models = self.list_models()
        self._write_log("model_update.log", f"START check_model_updates total={len(models)}")
        for m in models:
            if m.state != "ready" or not m.repo_id or m.source != "Hugging Face":
                continue
            try:
                api_url = f"https://huggingface.co/api/models/{m.repo_id}"
                req = urllib.request.Request(api_url, headers={"User-Agent": "Demo98-VietSub/2.4"})
                with urllib.request.urlopen(req, timeout=5.0, context=_ssl_context()) as resp:
                    info = json.loads(resp.read().decode("utf-8", errors="replace"))
                remote_sha = str(info.get("sha") or "")[:12]
                if remote_sha and m.installed_revision and m.installed_revision != "main" and remote_sha != m.installed_revision:
                    updates.append({
                        "model_id": m.id,
                        "name": m.name,
                        "current_rev": m.installed_revision,
                        "remote_rev": remote_sha,
                        "size_mb": m.size_mb,
                    })
            except Exception as exc:
                self._write_log("model_update.log", f"Skip {m.id}: {exc}")
        self._write_log("model_update.log", f"DONE updates_found={len(updates)}")
        return updates

    # ------------------------------------------------------------------
    # GỠ CÀI ĐẶT & KHÔI PHỤC PHIÊN BẢN TRƯỚC
    # ------------------------------------------------------------------
    def uninstall_model(self, model_id: str) -> tuple[bool, str]:
        entry = self.get_model(model_id)
        if entry is None:
            return False, "Không tìm thấy model."
        if entry.local_path and not entry.local_path.startswith("ollama://"):
            p = Path(entry.local_path)
            try:
                if p.is_file():
                    p.unlink(missing_ok=True)
                elif p.is_dir():
                    shutil.rmtree(p, ignore_errors=True)
            except Exception as exc:
                return False, f"Không thể xóa tệp model: {exc}"
        self._installed = self._load_json(self.installed_path, {})
        self._installed.pop(model_id, None)
        self._save_json(self.installed_path, self._installed)
        self.append_history("Gỡ cài đặt", entry.id, entry.name, "Thành công", "Đã xóa tệp model khỏi ổ đĩa.")
        return True, f"Đã gỡ cài đặt {entry.name}."

    def rollback_model(self, model_id: str) -> tuple[bool, str]:
        entry = self.get_model(model_id)
        if entry is None or not entry.local_path:
            return False, "Không có bản sao lưu cho model này."
        p = Path(entry.local_path)
        bak = p.with_suffix(p.suffix + ".bak")
        if not bak.exists():
            return False, "Chưa có tệp sao lưu (.bak) để khôi phục."
        shutil.copy2(bak, p)
        self.append_history("Khôi phục model", entry.id, entry.name, "Thành công", f"Khôi phục từ {bak.name}")
        return True, f"Đã khôi phục phiên bản trước của {entry.name}."

    # ------------------------------------------------------------------
    # 5 BỘ MODEL ĐỀ XUẤT THEO PHẦN CỨNG THỰC TẾ (ƯU TIÊN RTX 5060 8GB VRAM)
    # ------------------------------------------------------------------
    def get_recommended_packs(self, vram_gb: float = 0.0, ram_gb: float = 16.0, has_cuda: bool = False) -> list[RecommendedModelPack]:
        models_by_id = {m.id: m for m in self.list_models()}
        packs_spec = [
            (
                "light",
                "1. CẤU HÌNH NHẸ",
                "Tiết kiệm dung lượng, chạy nhanh trên laptop văn phòng (RAM 4–8GB).",
                ["whisper-tiny", "silero-vad-onnx", "piper-tts-vi", "rapidocr-multilingual"],
                (not has_cuda and ram_gb < 12),
            ),
            (
                "balanced",
                "2. CẤU HÌNH CÂN BẰNG",
                "Phù hợp máy 4–6GB VRAM (RTX 3050 / 3060) — cân bằng tốc độ & chất lượng.",
                ["whisper-small", "silero-vad-onnx", "uvr-kim-vocal-2", "piper-tts-vi", "rapidocr-multilingual"],
                (has_cuda and 3.5 <= vram_gb < 7.0),
            ),
            (
                "high_quality",
                "3. CẤU HÌNH CHẤT LƯỢNG CAO",
                "Tối ưu GPU 8GB+ VRAM (RTX 5060 / 4060 / 4070) — tách giọng & nhận diện điện ảnh.",
                ["whisper-large-v3-turbo", "silero-vad-onnx", "uvr-mdx-inst-hq3", "uvr-kim-vocal-2", "piper-tts-vi", "rapidocr-multilingual"],
                (has_cuda and vram_gb >= 7.0),
            ),
            (
                "movie_translate",
                "4. CẤU HÌNH CHUYÊN DỊCH PHIM",
                "Bộ đầy đủ cho dịch phim Trung/Anh/Nhật Offline + tách thoại + OCR phụ đề cứng.",
                ["whisper-large-v3-turbo", "silero-vad-onnx", "qwen2.5-7b-instruct", "uvr-kim-vocal-2", "rapidocr-multilingual"],
                False,
            ),
            (
                "cpu_only",
                "5. CẤU HÌNH CPU ONLY",
                "Không cần card rời NVIDIA — ưu tiên model ONNX & Whisper nhẹ.",
                ["whisper-base", "silero-vad-onnx", "piper-tts-vi", "rapidocr-multilingual"],
                (not has_cuda and ram_gb >= 12),
            ),
        ]

        out: list[RecommendedModelPack] = []
        for pid, name, sub, mids, is_rec in packs_spec:
            valid_ids = [mid for mid in mids if mid in models_by_id]
            missing = [mid for mid in valid_ids if models_by_id[mid].state != "ready"]
            est_mb = sum(models_by_id[mid].size_mb for mid in missing)
            out.append(RecommendedModelPack(pid, name, sub, valid_ids, is_rec, est_mb, missing))
        return out

    @staticmethod
    def _friendly_http_error(name: str, exc: Exception) -> str:
        if isinstance(exc, urllib.error.HTTPError):
            code_map = {
                403: "Không có quyền truy cập (HTTP 403 — có thể cần Hugging Face Token).",
                404: "Không tìm thấy tệp model trên máy chủ (HTTP 404 — đường dẫn đã đổi).",
                429: "Bị giới hạn tốc độ tải (HTTP 429 — vui lòng thử lại sau ít phút).",
                500: "Máy chủ nguồn gặp lỗi nội bộ (HTTP 500).",
                502: "Cổng máy chủ nguồn tạm gián đoạn (HTTP 502).",
                503: "Máy chủ nguồn đang quá tải (HTTP 503).",
            }
            return f"Tải '{name}' thất bại: {code_map.get(exc.code, f'HTTP {exc.code}')}"
        return f"Tải '{name}' thất bại: {_redact_secrets(str(exc))}"
