from __future__ import annotations

import importlib.util
import json
import logging
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.model_validator import ModelValidator, resolve_hf_snapshot_dir
from core.resource_manager.hardware import (
    HARDWARE_COMPAT_LABELS,
    HardwareProfile,
    classify_hardware_compatibility,
    detect_hardware_profile,
)
from core.task_queue import TaskCancelledError, TaskControl

_logger = logging.getLogger("demo98.auto_source")

_SECRET_RE = re.compile(r"(hf_[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._\-]{8,}|sk-[A-Za-z0-9]{10,}|AIza[A-Za-z0-9_\-]{12,})")


def _redact(text: str) -> str:
    return _SECRET_RE.sub("[REDACTED]", str(text or ""))


def _strict_ssl() -> ssl.SSLContext:
    """Luôn xác minh SSL mặc định của hệ thống — KHÔNG bao giờ tắt verify SSL."""
    return ssl.create_default_context()


def classify_http_error(exc: Exception, source_name: str = "") -> str:
    """Chuyển đổi lỗi mạng/HTTP sang thông báo tiếng Việt rõ ràng, không lộ token."""
    prefix = f"[{source_name}] " if source_name else ""
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        mapping = {
            401: "HTTP 401 — Cần xác thực tài khoản/Token hợp lệ.",
            403: "HTTP 403 — Bị từ chối quyền truy cập hoặc repository yêu cầu chấp nhận giấy phép.",
            404: "HTTP 404 — Không tìm thấy model hoặc đường dẫn đã thay đổi.",
            429: "HTTP 429 — Vượt giới hạn tần suất (rate limit), vui lòng thử lại sau ít phút.",
            500: "HTTP 500 — Máy chủ nhà cung cấp gặp lỗi nội bộ.",
            503: "HTTP 503 — Dịch vụ nhà cung cấp đang bảo trì hoặc quá tải.",
        }
        return prefix + mapping.get(code, f"HTTP {code} — Lỗi kết nối máy chủ.")
    if isinstance(exc, urllib.error.URLError):
        reason = _redact(str(exc.reason))
        low = reason.lower()
        if "ssl" in low or "certificate" in low:
            return prefix + "Lỗi chứng chỉ SSL (hệ thống không tắt xác minh SSL để đảm bảo an toàn)."
        if "10061" in low or "refused" in low:
            return prefix + "Kết nối bị từ chối (dịch vụ cục bộ chưa khởi động)."
        if "getaddrinfo" in low or "name or service" in low:
            return prefix + "Lỗi DNS hoặc mất kết nối Internet."
        if "timed out" in low or "timeout" in low:
            return prefix + "Hết thời gian chờ kết nối (Timeout)."
        return prefix + f"Lỗi mạng: {reason}"
    if isinstance(exc, TimeoutError):
        return prefix + "Hết thời gian chờ kết nối (Timeout)."
    return prefix + _redact(str(exc))


def _http_get_json(url: str, *, timeout: float = 12.0, headers: dict[str, str] | None = None, source_name: str = "") -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Demo98-VietSub/3.0",
            "Accept": "application/json",
            **(headers or {}),
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_strict_ssl()) as resp:
            ctype = str(resp.headers.get("Content-Type", "")).lower()
            raw = resp.read().decode("utf-8", errors="replace")
            if raw.lstrip().startswith("<") or ("text/html" in ctype and "json" not in ctype):
                raise RuntimeError(f"[{source_name}] API trả về trang HTML thay vì JSON (có thể bị chặn hoặc sai endpoint).")
            return json.loads(raw)
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(classify_http_error(exc, source_name=source_name)) from exc


# ==============================================================================
# 1. OLLAMA PROVIDER (API trực tiếp http://127.0.0.1:11434)
# ==============================================================================
class OllamaProvider:
    OFFICIAL_DOWNLOAD_URL = "https://ollama.com/download/windows"
    OFFICIAL_LIBRARY_URL = "https://ollama.com/library"

    def __init__(self, base_url: str = "http://127.0.0.1:11434") -> None:
        self.base_url = base_url.rstrip("/")

    def get_version(self, timeout: float = 3.0) -> tuple[bool, str, str]:
        """GET /api/version -> (running, version, error_msg)."""
        try:
            data = _http_get_json(f"{self.base_url}/api/version", timeout=timeout, source_name="Ollama")
            return True, str(data.get("version", "") or "unknown"), ""
        except Exception as exc:
            return False, "", str(exc)

    def list_local_tags(self, timeout: float = 4.0) -> dict[str, dict[str, Any]]:
        """GET /api/tags -> chỉ phản ánh model ĐÃ CÀI LOCAL (không coi là bản mới nhất trên web)."""
        data = _http_get_json(f"{self.base_url}/api/tags", timeout=timeout, source_name="Ollama")
        out: dict[str, dict[str, Any]] = {}
        for m in data.get("models") or []:
            name = str(m.get("name", "") or "").strip()
            if name:
                out[name] = {
                    "name": name,
                    "digest": str(m.get("digest", "") or ""),
                    "size_bytes": int(m.get("size", 0) or 0),
                    "modified_at": str(m.get("modified_at", "") or ""),
                    "details": dict(m.get("details") or {}),
                }
        return out

    def show_model(self, tag: str, timeout: float = 5.0) -> dict[str, Any]:
        """POST /api/show -> đọc quantization, parameter_size, family thực tế."""
        payload = json.dumps({"name": tag}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/show",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except Exception as exc:
            raise RuntimeError(classify_http_error(exc, source_name="Ollama")) from exc

    def list_running(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        """GET /api/ps -> danh sách model đang nạp trong VRAM/RAM."""
        try:
            data = _http_get_json(f"{self.base_url}/api/ps", timeout=timeout, source_name="Ollama")
            return list(data.get("models") or [])
        except Exception:
            return []

    def pull_model_stream(
        self,
        tag: str,
        *,
        on_progress: Callable[[float, int, int, float, str], None] | None = None,
        control: TaskControl | None = None,
        timeout: float = 600.0,
    ) -> dict[str, Any]:
        """
        POST /api/pull (stream=true): tổng hợp tiến trình chính xác theo từng lớp digest.
        KHÔNG báo hoàn thành khi mới tải xong 1 lớp!
        """
        payload = json.dumps({"model": tag, "stream": True}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        layers: dict[str, tuple[int, int]] = {}  # digest -> (completed, total)
        t0 = time.monotonic()
        final_status = ""
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                for raw_line in resp:
                    if control is not None and control.is_cancelled():
                        raise TaskCancelledError("Đã hủy tải model Ollama.")
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    evt = json.loads(line)
                    if evt.get("error"):
                        raise RuntimeError(f"[Ollama] {evt['error']}")
                    status = str(evt.get("status", "") or "")
                    digest = str(evt.get("digest", "") or "")
                    total = int(evt.get("total", 0) or 0)
                    completed = int(evt.get("completed", 0) or 0)
                    if digest and total > 0:
                        layers[digest] = (min(completed, total), total)

                    sum_dl = sum(v[0] for v in layers.values())
                    sum_tot = sum(v[1] for v in layers.values())
                    pct = (sum_dl / sum_tot * 100.0) if sum_tot > 0 else (100.0 if status == "success" else 0.0)
                    elapsed = max(0.1, time.monotonic() - t0)
                    speed_mbps = (sum_dl / (1024 * 1024)) / elapsed
                    final_status = status
                    if on_progress is not None:
                        on_progress(min(99.0 if status != "success" else 100.0, pct), sum_dl, sum_tot, speed_mbps, status)
        except TaskCancelledError:
            raise
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(classify_http_error(exc, source_name="Ollama")) from exc

        if final_status != "success":
            raise RuntimeError(f"[Ollama] Tải '{tag}' kết thúc chưa trọn vẹn (status={final_status!r}).")

        # Hậu kiểm: quét lại /api/tags & /api/show
        tags = self.list_local_tags()
        info = self.show_model(tag)
        details = info.get("details") or {}
        return {
            "tag": tag,
            "installed": tag in tags or any(k.startswith(tag) for k in tags),
            "quantization": str(details.get("quantization_level", "") or ""),
            "parameter_size": str(details.get("parameter_size", "") or ""),
            "family": str(details.get("family", "") or ""),
            "size_bytes": tags.get(tag, {}).get("size_bytes", 0),
        }

    def test_translate(self, tag: str, sample_text: str = "Hello, welcome to Demo98 VietSub.", timeout: float = 45.0) -> tuple[bool, str, float]:
        """Chạy thử dịch thuật Offline thật qua POST /api/chat (fallback /api/generate)."""
        t0 = time.monotonic()
        prompt = f"Dịch ngắn gọn, tự nhiên sang tiếng Việt (chỉ trả về bản dịch): {sample_text}"
        chat_payload = json.dumps({
            "model": tag,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
        }).encode("utf-8")
        try:
            req = urllib.request.Request(
                f"{self.base_url}/api/chat",
                data=chat_payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                txt = str((data.get("message") or {}).get("content", "") or "").strip()
                if txt:
                    return True, txt, round((time.monotonic() - t0) * 1000.0, 1)
        except Exception:
            pass

        # Fallback /api/generate
        gen_payload = json.dumps({"model": tag, "prompt": prompt, "stream": False}).encode("utf-8")
        req2 = urllib.request.Request(
            f"{self.base_url}/api/generate",
            data=gen_payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req2, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                txt = str(data.get("response", "") or "").strip()
                return bool(txt), txt or "(Không nhận được phản hồi)", round((time.monotonic() - t0) * 1000.0, 1)
        except Exception as exc:
            return False, classify_http_error(exc, source_name="Ollama"), round((time.monotonic() - t0) * 1000.0, 1)


# ==============================================================================
# 2. HUGGING FACE PROVIDER (HfApi + API chính thức https://huggingface.co/api/models/)
# ==============================================================================
class HuggingFaceProvider:
    API_BASE = "https://huggingface.co/api/models"

    def fetch_metadata(self, repo_id: str, timeout: float = 12.0) -> dict[str, Any]:
        """Lấy metadata thật (revision sha, license, gated, danh sách file & dung lượng thật) trước khi tải."""
        # Ưu tiên SDK chính thức huggingface_hub nếu đã cài
        if importlib.util.find_spec("huggingface_hub") is not None:
            try:
                from huggingface_hub import HfApi  # type: ignore

                info = HfApi().model_info(repo_id, files_metadata=True, timeout=timeout)
                files = []
                for sib in getattr(info, "siblings", None) or []:
                    files.append({
                        "filename": str(getattr(sib, "rfilename", "") or ""),
                        "size_bytes": int(getattr(sib, "size", 0) or 0),
                    })
                card = getattr(info, "card_data", None)
                lic = str(getattr(card, "license", "") or "") if card is not None else ""
                return {
                    "repo_id": repo_id,
                    "revision": str(getattr(info, "sha", "") or "")[:12],
                    "full_sha": str(getattr(info, "sha", "") or ""),
                    "gated": bool(getattr(info, "gated", False)),
                    "license": lic,
                    "files": files,
                    "manifest": self.select_minimal_manifest(files),
                }
            except Exception as exc:
                _logger.debug("HfApi fallback to REST for %s: %s", repo_id, _redact(str(exc)))

        data = _http_get_json(f"{self.API_BASE}/{repo_id}", timeout=timeout, source_name="HuggingFace")
        files = [
            {
                "filename": str(s.get("rfilename", "") or ""),
                "size_bytes": int((s.get("lfs") or {}).get("size", 0) or s.get("size", 0) or 0),
            }
            for s in (data.get("siblings") or [])
        ]
        card = data.get("cardData") or {}
        return {
            "repo_id": repo_id,
            "revision": str(data.get("sha", "") or "")[:12],
            "full_sha": str(data.get("sha", "") or ""),
            "gated": bool(data.get("gated", False)),
            "license": str(card.get("license", "") or ""),
            "files": files,
            "manifest": self.select_minimal_manifest(files),
        }

    @staticmethod
    def select_minimal_manifest(files: list[dict[str, Any]]) -> dict[str, Any]:
        """
        Chọn đúng bộ file cần thiết theo manifest thực tế của repo.
        KHÔNG tải trùng đồng thời cả model.safetensors và pytorch_model.bin!
        """
        names = {f["filename"]: f["size_bytes"] for f in files if f.get("filename")}
        config_candidates = [
            "config.json",
            "generation_config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "sentencepiece.bpe.model",
            "source.spm",
            "target.spm",
            "vocab.json",
            "vocabulary.txt",
            "vocabulary.json",
            "preprocessor_config.json",
        ]
        selected: list[str] = [n for n in config_candidates if n in names]

        # Chọn duy nhất 1 định dạng trọng số ưu tiên: model.safetensors > model.bin (CT2) > pytorch_model.bin
        if "model.safetensors" in names:
            selected.append("model.safetensors")
        elif "model.bin" in names:
            selected.append("model.bin")
        elif "pytorch_model.bin" in names:
            selected.append("pytorch_model.bin")
        else:
            # Sharded safetensors nếu có
            shards = [n for n in names if n.endswith(".safetensors") or n == "model.safetensors.index.json"]
            selected.extend(sorted(shards))

        total_bytes = sum(names.get(n, 0) for n in selected)
        return {"files": selected, "total_bytes": total_bytes}

    def download_manifest(
        self,
        repo_id: str,
        dest_dir: Path,
        *,
        on_progress: Callable[[float, int, int, float, str], None] | None = None,
        control: TaskControl | None = None,
    ) -> dict[str, Any]:
        """Tải đúng manifest thực tế của repo qua huggingface_hub (không thực thi mã từ xa)."""
        if importlib.util.find_spec("huggingface_hub") is None:
            raise RuntimeError("Thiếu thư viện 'huggingface_hub'. Vui lòng cài đặt trước khi tải từ Hugging Face.")
        from huggingface_hub import hf_hub_download  # type: ignore

        meta = self.fetch_metadata(repo_id)
        if meta.get("gated"):
            raise RuntimeError(f"Repository '{repo_id}' yêu cầu chấp nhận giấy phép và đăng nhập Hugging Face.")
        manifest_files: list[str] = list((meta.get("manifest") or {}).get("files") or [])
        if not manifest_files:
            raise RuntimeError(f"Không tìm thấy file trọng số/cấu hình hợp lệ trong '{repo_id}'.")

        dest_dir.mkdir(parents=True, exist_ok=True)
        total_bytes = int((meta.get("manifest") or {}).get("total_bytes") or 0)
        done_bytes = 0
        t0 = time.monotonic()

        for idx, fname in enumerate(manifest_files):
            if control is not None and control.is_cancelled():
                raise TaskCancelledError("Đã hủy tải model Hugging Face.")
            if on_progress is not None:
                pct = (idx / max(1, len(manifest_files))) * 95.0
                on_progress(pct, done_bytes, total_bytes, 0.0, f"Đang tải {fname}...")
            out_path = Path(
                hf_hub_download(
                    repo_id=repo_id,
                    filename=fname,
                    local_dir=str(dest_dir),
                )
            )
            if out_path.is_file():
                done_bytes += out_path.stat().st_size
            elapsed = max(0.1, time.monotonic() - t0)
            if on_progress is not None:
                pct = ((idx + 1) / max(1, len(manifest_files))) * 98.0
                on_progress(pct, done_bytes, max(total_bytes, done_bytes), (done_bytes / (1024 * 1024)) / elapsed, f"Đã tải {fname}")

        # Lưu thông tin revision thực tế
        (dest_dir / ".d98_manifest.json").write_text(
            json.dumps(
                {
                    "repo_id": repo_id,
                    "revision": meta.get("revision", ""),
                    "full_sha": meta.get("full_sha", ""),
                    "license": meta.get("license", ""),
                    "files": manifest_files,
                    "downloaded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        return {"repo_id": repo_id, "revision": meta.get("revision", ""), "files": manifest_files, "size_bytes": done_bytes}

    def test_translate_offline(self, local_dir: Path, sample_text: str = "Hello, welcome to Demo98 VietSub.") -> tuple[bool, str, float]:
        """Khởi tạo model Offline 100% (local_files_only=True, trust_remote_code=False) và dịch thử."""
        if importlib.util.find_spec("transformers") is None:
            return False, "Thiếu thư viện 'transformers' để chạy dịch Offline Hugging Face.", 0.0
        t0 = time.monotonic()
        try:
            from transformers import AutoModelForSeq2SeqLM, AutoTokenizer  # type: ignore

            resolved = resolve_hf_snapshot_dir(local_dir)
            tok = AutoTokenizer.from_pretrained(str(resolved), local_files_only=True, trust_remote_code=False)
            model = AutoModelForSeq2SeqLM.from_pretrained(str(resolved), local_files_only=True, trust_remote_code=False)
            inputs = tok(sample_text, return_tensors="pt")
            gen_kwargs: dict[str, Any] = {"max_new_tokens": 64}
            if hasattr(tok, "convert_tokens_to_ids") and "vie_Latn" in getattr(tok, "get_vocab", lambda: {})():
                gen_kwargs["forced_bos_token_id"] = tok.convert_tokens_to_ids("vie_Latn")
            out_ids = model.generate(**inputs, **gen_kwargs)
            decoded = tok.batch_decode(out_ids, skip_special_tokens=True)[0].strip()
            return bool(decoded), decoded, round((time.monotonic() - t0) * 1000.0, 1)
        except Exception as exc:
            return False, _redact(str(exc)), round((time.monotonic() - t0) * 1000.0, 1)


# ==============================================================================
# 3. GITHUB RELEASE PROVIDER (https://api.github.com)
# ==============================================================================
class GitHubReleaseProvider:
    API_BASE = "https://api.github.com/repos"

    def fetch_latest_release(self, owner_repo: str, timeout: float = 10.0) -> dict[str, Any]:
        data = _http_get_json(f"{self.API_BASE}/{owner_repo}/releases/latest", timeout=timeout, source_name="GitHub")
        assets = [
            {
                "name": str(a.get("name", "") or ""),
                "size_bytes": int(a.get("size", 0) or 0),
                "download_url": str(a.get("browser_download_url", "") or ""),
            }
            for a in (data.get("assets") or [])
        ]
        return {
            "repo": owner_repo,
            "tag": str(data.get("tag_name", "") or ""),
            "published_at": str(data.get("published_at", "") or ""),
            "html_url": str(data.get("html_url", "") or ""),
            "assets": assets,
        }


# ==============================================================================
# 4. MODEL SOURCE MANAGER (Trung tâm quản lý nguồn cho 7 model ưu tiên + hệ thống)
# ==============================================================================
@dataclass
class SmartModelRecord:
    id: str
    name: str
    provider: str  # "ollama" | "huggingface" | "github" | "local"
    repo_or_tag: str
    official_url: str
    category: str  # "translate_offline" | "stt" | "audio_sep"
    current_version: str = "Chưa cài"
    available_version: str = "Chưa kiểm tra"
    size_mb: float = 0.0
    actual_size_bytes: int = 0
    min_ram_gb: float = 4.0
    min_vram_gb: float = 2.0
    quantization: str = ""
    license: str = ""
    local_path: str = ""
    installed: bool = False
    status: str = "not_installed"  # not_installed | ready | update_available | downloading | error | unchecked
    compat_code: str = "unchecked"
    compat_label: str = "Chưa kiểm tra"
    compat_detail: str = ""
    description: str = ""
    error_message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


PRIORITY_MODEL_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "qwen2.5:3b",
        "name": "Qwen 2.5 3B (Q4_K_M)",
        "provider": "ollama",
        "repo_or_tag": "qwen2.5:3b",
        "official_url": "https://ollama.com/library/qwen2.5",
        "category": "translate_offline",
        "est_size_mb": 1950.0,
        "min_ram_gb": 6.0,
        "min_vram_gb": 2.6,
        "quantization": "Q4_K_M",
        "description": "Dịch Trung/Anh/Nhật → Việt nhanh, mượt, tối ưu cho GPU 4GB VRAM.",
    },
    {
        "id": "qwen2.5:7b",
        "name": "Qwen 2.5 7B (Q4_K_M)",
        "provider": "ollama",
        "repo_or_tag": "qwen2.5:7b",
        "official_url": "https://ollama.com/library/qwen2.5",
        "category": "translate_offline",
        "est_size_mb": 4700.0,
        "min_ram_gb": 10.0,
        "min_vram_gb": 5.5,
        "quantization": "Q4_K_M",
        "description": "Dịch ngữ cảnh phim dài & cổ trang chất lượng cao (cần >= 6GB VRAM hoặc GPU Offload).",
    },
    {
        "id": "gemma2:2b",
        "name": "Gemma 2 2B (Q4_K_M)",
        "provider": "ollama",
        "repo_or_tag": "gemma2:2b",
        "official_url": "https://ollama.com/library/gemma2",
        "category": "translate_offline",
        "est_size_mb": 1600.0,
        "min_ram_gb": 4.5,
        "min_vram_gb": 2.1,
        "quantization": "Q4_K_M",
        "description": "Model siêu nhẹ từ Google, tốc độ dịch nhanh trên cả máy RAM thấp.",
    },
    {
        "id": "llama3.2:3b",
        "name": "Llama 3.2 3B (Q4_K_M)",
        "provider": "ollama",
        "repo_or_tag": "llama3.2:3b",
        "official_url": "https://ollama.com/library/llama3.2",
        "category": "translate_offline",
        "est_size_mb": 2000.0,
        "min_ram_gb": 6.0,
        "min_vram_gb": 2.7,
        "quantization": "Q4_K_M",
        "description": "Model đa năng từ Meta, phù hợp dịch Anh → Việt và viết lời Review.",
    },
    {
        "id": "deepseek-r1:7b",
        "name": "DeepSeek-R1 7B (Q4_K_M)",
        "provider": "ollama",
        "repo_or_tag": "deepseek-r1:7b",
        "official_url": "https://ollama.com/library/deepseek-r1",
        "category": "translate_offline",
        "est_size_mb": 4700.0,
        "min_ram_gb": 10.0,
        "min_vram_gb": 5.5,
        "quantization": "Q4_K_M",
        "description": "Suy luận ngữ cảnh sâu cho kịch bản phim & review phân tích.",
    },
    {
        "id": "facebook/nllb-200-distilled-600M",
        "name": "NLLB-200 Distilled 600M",
        "provider": "huggingface",
        "repo_or_tag": "facebook/nllb-200-distilled-600M",
        "official_url": "https://huggingface.co/facebook/nllb-200-distilled-600M",
        "category": "translate_offline",
        "est_size_mb": 2400.0,
        "min_ram_gb": 4.0,
        "min_vram_gb": 1.8,
        "quantization": "FP16/FP32",
        "description": "Dịch máy chuyên dụng 200 ngôn ngữ của Meta (hoạt động 100% Offline, không cần API Key).",
    },
    {
        "id": "Helsinki-NLP/opus-mt-en-vi",
        "name": "MarianMT (OPUS-MT EN → VI)",
        "provider": "huggingface",
        "repo_or_tag": "Helsinki-NLP/opus-mt-en-vi",
        "official_url": "https://huggingface.co/Helsinki-NLP/opus-mt-en-vi",
        "category": "translate_offline",
        "est_size_mb": 300.0,
        "min_ram_gb": 2.0,
        "min_vram_gb": 0.6,
        "quantization": "FP32",
        "description": "Dịch Anh → Việt siêu nhẹ (~300MB), chạy mượt ngay cả trên CPU thuần.",
    },
)


class ModelSourceManager:
    """Bộ quản lý nguồn tải tập trung (Ollama + HuggingFace + GitHub) cho Demo98 VietSub."""

    MAX_CONCURRENT_DOWNLOADS = 2

    def __init__(self, models_root: Path | None = None) -> None:
        self.models_root = Path(models_root or "models")
        self.models_root.mkdir(parents=True, exist_ok=True)
        self.ollama = OllamaProvider()
        self.hf = HuggingFaceProvider()
        self.github = GitHubReleaseProvider()
        self.validator = ModelValidator()
        self._dl_sem = threading.Semaphore(self.MAX_CONCURRENT_DOWNLOADS)
        self._active_downloads: set[str] = set()
        self._lock = threading.Lock()
        self.hardware: HardwareProfile = detect_hardware_profile(self.models_root)
        self.ollama_running: bool = False
        self.ollama_version: str = ""
        self.source_health: dict[str, dict[str, Any]] = {}
        self.records: dict[str, SmartModelRecord] = {}
        self._init_local_records()

    def _hf_local_dir(self, repo_id: str) -> Path:
        safe = repo_id.replace("/", "--")
        return self.models_root / "hf_translate" / safe

    def _init_local_records(self) -> None:
        for spec in PRIORITY_MODEL_SPECS:
            code, detail = classify_hardware_compatibility(
                self.hardware,
                min_ram_gb=float(spec["min_ram_gb"]),
                min_vram_gb=float(spec["min_vram_gb"]),
                est_size_mb=float(spec["est_size_mb"]),
            )
            lbl, _col = HARDWARE_COMPAT_LABELS.get(code, ("Chưa kiểm tra", "#94A3B8"))
            rec = SmartModelRecord(
                id=spec["id"],
                name=spec["name"],
                provider=spec["provider"],
                repo_or_tag=spec["repo_or_tag"],
                official_url=spec["official_url"],
                category=spec["category"],
                size_mb=float(spec["est_size_mb"]),
                min_ram_gb=float(spec["min_ram_gb"]),
                min_vram_gb=float(spec["min_vram_gb"]),
                quantization=str(spec["quantization"]),
                compat_code=code,
                compat_label=lbl,
                compat_detail=detail,
                description=str(spec["description"]),
            )
            if rec.provider == "huggingface":
                ld = self._hf_local_dir(rec.repo_or_tag)
                if ld.is_dir() and any(ld.iterdir()):
                    rec.local_path = str(ld)
                    rec.installed = True
                    rec.status = "ready"
                    mf = ld / ".d98_manifest.json"
                    if mf.is_file():
                        try:
                            mdata = json.loads(mf.read_text(encoding="utf-8"))
                            rec.current_version = str(mdata.get("revision", "local"))
                            rec.license = str(mdata.get("license", ""))
                        except Exception:
                            rec.current_version = "local"
                    else:
                        rec.current_version = "local"
            self.records[rec.id] = rec

    def check_all_sources(self, *, check_remote_hf: bool = True, check_github_uvr: bool = True) -> dict[str, Any]:
        """
        Kết nối thực tế các nguồn (Ollama local, HuggingFace API, GitHub API) trong luồng nền.
        KHÔNG tải trọng số khi chỉ kiểm tra! Nếu 1 nguồn lỗi, các nguồn còn lại vẫn hoạt động bình thường.
        """
        self.hardware = detect_hardware_profile(self.models_root)

        # 1. Ollama local API (/api/version + /api/tags + /api/show)
        ok_ol, ol_ver, ol_err = self.ollama.get_version()
        self.ollama_running = ok_ol
        self.ollama_version = ol_ver
        local_ollama: dict[str, dict[str, Any]] = {}
        if ok_ol:
            try:
                local_ollama = self.ollama.list_local_tags()
                self.source_health["ollama"] = {
                    "ok": True,
                    "url": self.ollama.base_url,
                    "version": ol_ver,
                    "local_models": len(local_ollama),
                    "message": f"Ollama v{ol_ver} đang hoạt động ({len(local_ollama)} model cục bộ).",
                }
            except Exception as exc:
                self.source_health["ollama"] = {"ok": False, "url": self.ollama.base_url, "message": str(exc)}
        else:
            self.source_health["ollama"] = {
                "ok": False,
                "url": self.ollama.base_url,
                "message": ol_err or "Ollama chưa khởi động hoặc chưa được cài đặt.",
            }

        for rec in self.records.values():
            if rec.provider == "ollama":
                matched = local_ollama.get(rec.repo_or_tag) or next(
                    (v for k, v in local_ollama.items() if k.split(":")[0] == rec.repo_or_tag.split(":")[0] and k.startswith(rec.repo_or_tag)),
                    None,
                )
                if matched:
                    rec.installed = True
                    rec.status = "ready"
                    rec.actual_size_bytes = int(matched.get("size_bytes", 0))
                    if rec.actual_size_bytes > 0:
                        rec.size_mb = round(rec.actual_size_bytes / (1024 * 1024), 1)
                    rec.current_version = (matched.get("digest", "")[:12] or "installed")
                    details = matched.get("details") or {}
                    if details.get("quantization_level"):
                        rec.quantization = str(details["quantization_level"])
                    # Lưu ý quan trọng: /api/tags chỉ là local -> không tự bịa là mới nhất trên web!
                    rec.available_version = "Chưa kiểm tra"
                else:
                    rec.installed = False
                    rec.current_version = "Chưa cài"
                    rec.available_version = rec.repo_or_tag if ok_ol else "Chưa kiểm tra"
                    rec.status = "not_installed"

        # 2. Hugging Face official API (chỉ đọc metadata JSON, KHÔNG tải trọng số)
        if check_remote_hf:
            hf_ok_cnt = 0
            hf_err_last = ""
            for rec in self.records.values():
                if rec.provider != "huggingface":
                    continue
                try:
                    meta = self.hf.fetch_metadata(rec.repo_or_tag)
                    hf_ok_cnt += 1
                    rev = str(meta.get("revision", "") or "")
                    rec.available_version = rev or "main"
                    rec.license = str(meta.get("license", "") or rec.license)
                    tot_b = int((meta.get("manifest") or {}).get("total_bytes") or 0)
                    if tot_b > 0:
                        rec.size_mb = round(tot_b / (1024 * 1024), 1)
                    if rec.installed and rev and rec.current_version not in ("", "Chưa cài", "local") and rec.current_version != rev:
                        rec.status = "update_available"
                    elif rec.installed:
                        rec.status = "ready"
                    rec.error_message = ""
                except Exception as exc:
                    hf_err_last = str(exc)
                    rec.available_version = "Chưa kiểm tra"
                    rec.error_message = hf_err_last
            self.source_health["huggingface"] = {
                "ok": hf_ok_cnt > 0,
                "url": self.hf.API_BASE,
                "models_verified": hf_ok_cnt,
                "message": f"Đã xác minh metadata {hf_ok_cnt} repository Hugging Face." if hf_ok_cnt > 0 else hf_err_last,
            }

        # 3. GitHub Releases API (UVR)
        if check_github_uvr:
            try:
                rel = self.github.fetch_latest_release("Anjok07/ultimatevocalremovergui")
                self.source_health["github_uvr"] = {
                    "ok": True,
                    "url": rel.get("html_url", ""),
                    "latest_tag": rel.get("tag", ""),
                    "message": f"UVR GitHub sẵn sàng (bản mới nhất: {rel.get('tag', '')}).",
                }
            except Exception as exc:
                self.source_health["github_uvr"] = {"ok": False, "url": "https://github.com/Anjok07/ultimatevocalremovergui", "message": str(exc)}

        # Cập nhật phân loại tương thích phần cứng theo dung lượng thực vừa đo
        for rec in self.records.values():
            code, detail = classify_hardware_compatibility(
                self.hardware,
                min_ram_gb=rec.min_ram_gb,
                min_vram_gb=rec.min_vram_gb,
                est_size_mb=rec.size_mb,
            )
            lbl, _col = HARDWARE_COMPAT_LABELS.get(code, ("Chưa kiểm tra", "#94A3B8"))
            rec.compat_code = code
            rec.compat_label = lbl
            rec.compat_detail = detail

        return {
            "sources": dict(self.source_health),
            "models": [r.to_dict() for r in self.records.values()],
        }

    def download_model(
        self,
        model_id: str,
        *,
        on_progress: Callable[[float, int, int, float, str], None] | None = None,
        control: TaskControl | None = None,
    ) -> dict[str, Any]:
        """Tải model trực tiếp từ Ollama API hoặc HuggingFace Hub (giới hạn 2 tải đồng thời, chống tải trùng)."""
        rec = self.records.get(model_id)
        if rec is None:
            raise KeyError(f"Không tìm thấy model '{model_id}'.")
        with self._lock:
            if model_id in self._active_downloads:
                raise RuntimeError(f"Model '{rec.name}' đang được tải xuống.")
            self._active_downloads.add(model_id)

        rec.status = "downloading"
        try:
            with self._dl_sem:
                if rec.provider == "ollama":
                    ok_ol, _, err_ol = self.ollama.get_version()
                    if not ok_ol:
                        raise RuntimeError(
                            f"Ollama chưa hoạt động ({err_ol}). Vui lòng khởi động hoặc cài Ollama từ {self.ollama.OFFICIAL_DOWNLOAD_URL}."
                        )
                    res = self.ollama.pull_model_stream(rec.repo_or_tag, on_progress=on_progress, control=control)
                    rec.installed = bool(res.get("installed"))
                    rec.quantization = res.get("quantization") or rec.quantization
                    rec.actual_size_bytes = int(res.get("size_bytes", 0))
                    if rec.actual_size_bytes > 0:
                        rec.size_mb = round(rec.actual_size_bytes / (1024 * 1024), 1)
                    rec.status = "ready" if rec.installed else "error"
                    return res
                elif rec.provider == "huggingface":
                    dest = self._hf_local_dir(rec.repo_or_tag)
                    res = self.hf.download_manifest(rec.repo_or_tag, dest, on_progress=on_progress, control=control)
                    rec.local_path = str(dest)
                    rec.installed = True
                    rec.current_version = str(res.get("revision", "local"))
                    rec.actual_size_bytes = int(res.get("size_bytes", 0))
                    rec.status = "ready"
                    return res
                else:
                    raise RuntimeError(f"Chưa hỗ trợ tải trực tiếp cho nguồn '{rec.provider}'.")
        except Exception as exc:
            rec.status = "error"
            rec.error_message = str(exc)
            raise
        finally:
            with self._lock:
                self._active_downloads.discard(model_id)

    def test_translate(self, model_id: str, sample_text: str = "Hello, welcome to Demo98 VietSub.") -> dict[str, Any]:
        """Dịch thử Offline thực tế — KHÔNG yêu cầu Gemini API Key hay Internet sau khi cài."""
        rec = self.records.get(model_id)
        if rec is None:
            raise KeyError(f"Không tìm thấy model '{model_id}'.")
        if not rec.installed:
            return {"ok": False, "model_id": model_id, "output": "", "latency_ms": 0.0, "message": "Model chưa được cài đặt."}
        if rec.provider == "ollama":
            ok, out, lat = self.ollama.test_translate(rec.repo_or_tag, sample_text)
            return {"ok": ok, "model_id": model_id, "output": out, "latency_ms": lat, "message": "Dịch thử Ollama thành công." if ok else out}
        if rec.provider == "huggingface":
            ok, out, lat = self.hf.test_translate_offline(Path(rec.local_path), sample_text)
            return {"ok": ok, "model_id": model_id, "output": out, "latency_ms": lat, "message": "Dịch thử Offline HF thành công." if ok else out}
        return {"ok": False, "model_id": model_id, "output": "", "latency_ms": 0.0, "message": "Model không thuộc nhóm dịch thuật."}

    def list_ready_offline_translation_models(self) -> list[dict[str, Any]]:
        """Trả về danh sách model dịch Offline đã sẵn sàng để đồng bộ sang Dịch SRT / Dịch Video / Review."""
        return [
            r.to_dict()
            for r in self.records.values()
            if r.installed and r.status == "ready" and r.category == "translate_offline"
        ]
