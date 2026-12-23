from __future__ import annotations

import datetime
import json
import os
import shutil
import ssl
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _append_log(logs_dir: Path, filename: str, message: str) -> None:
    try:
        logs_dir.mkdir(parents=True, exist_ok=True)
        with (logs_dir / filename).open("a", encoding="utf-8") as fh:
            fh.write(f"[{_utc_now()}] {message}\n")
    except Exception:
        pass


# Ánh xạ chính xác repository chính thức và danh sách file cấu hình/từ vựng bắt buộc cho từng model Whisper CTranslate2
WHISPER_OFFICIAL_REPOS: dict[str, dict[str, Any]] = {
    "faster-whisper-tiny": {
        "repo_id": "Systran/faster-whisper-tiny",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.txt"],
        "optional_files": [],
    },
    "faster-whisper-base": {
        "repo_id": "Systran/faster-whisper-base",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.txt"],
        "optional_files": [],
    },
    "faster-whisper-small": {
        "repo_id": "Systran/faster-whisper-small",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.txt"],
        "optional_files": [],
    },
    "faster-whisper-medium": {
        "repo_id": "Systran/faster-whisper-medium",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.txt"],
        "optional_files": [],
    },
    "faster-whisper-large-v3": {
        "repo_id": "Systran/faster-whisper-large-v3",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.json"],
        "optional_files": ["preprocessor_config.json"],
    },
    "whisper-large-v3-turbo": {
        "repo_id": "Systran/faster-whisper-large-v3-turbo",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.json"],
        "optional_files": ["preprocessor_config.json"],
    },
    "kotoba-whisper-v2": {
        "repo_id": "kotoba-tech/kotoba-whisper-v2.0-faster",
        "required_files": ["model.bin", "config.json", "tokenizer.json", "vocabulary.json"],
        "optional_files": ["preprocessor_config.json"],
    },
}


@dataclass
class ModelValidationReport:
    valid: bool
    model_name: str
    model_dir: str
    resolved_dir: str = ""
    repo_id: str = ""
    backend: str = "faster_whisper"
    missing_files: list[str] = field(default_factory=list)
    corrupted_files: list[str] = field(default_factory=list)
    partial_files: list[str] = field(default_factory=list)
    reason: str = ""
    suggested_fix: str = ""


class ModelIntegrityError(RuntimeError):
    """Ngoại lệ có cấu trúc khi model thiếu tệp (vocabulary/config/model.bin) hoặc bị hỏng."""

    def __init__(self, report: ModelValidationReport, operation: str = "Tách phụ đề AI") -> None:
        self.report = report
        self.operation = operation
        super().__init__(report.reason or f"Model '{report.model_name}' bị thiếu hoặc hỏng dữ liệu.")


def _looks_like_html(path: Path) -> bool:
    """Phát hiện file tải nhầm trang HTML lỗi (404/403/captive portal) thay vì dữ liệu model."""
    try:
        with path.open("rb") as fh:
            head = fh.read(256).lstrip().lower()
        return head.startswith((b"<!doctype html", b"<html", b"<head", b"<?xml"))
    except Exception:
        return False


def _is_valid_json_file(path: Path) -> tuple[bool, str]:
    try:
        if path.stat().st_size == 0:
            return False, "file rỗng (0 byte)"
        if _looks_like_html(path):
            return False, "tải nhầm trang HTML thay vì JSON"
        json.loads(path.read_text(encoding="utf-8"))
        return True, ""
    except Exception as exc:
        return False, f"JSON lỗi cú pháp ({exc})"


def resolve_hf_snapshot_dir(path_or_ref: str | Path) -> Path:
    """
    Tự động nhận diện thư mục chứa model thực tế:
    - Nếu là thư mục Hugging Face cache (`models--xxx/refs/main` + `snapshots/<rev>/`):
      ưu tiên đọc `refs/main` -> trỏ đúng vào `snapshots/<rev>/`.
    - Nếu chứa thư mục con có `model.bin`: trỏ đúng vào thư mục chứa `model.bin`.
    - Hỗ trợ đầy đủ đường dẫn Windows có dấu tiếng Việt và khoảng trắng.
    """
    p = Path(path_or_ref)
    if not p.exists():
        return p
    if p.is_file():
        return p.parent

    # 1. Thư mục đã chứa trực tiếp model.bin
    if (p / "model.bin").is_file():
        return p

    # 2. Cấu trúc Hugging Face Hub cache: models--xxx/refs/main -> snapshots/<rev>
    snapshots_dir = p / "snapshots"
    refs_main = p / "refs" / "main"
    if snapshots_dir.is_dir():
        if refs_main.is_file():
            try:
                rev = refs_main.read_text(encoding="utf-8").strip()
                cand = snapshots_dir / rev
                if cand.is_dir() and (cand / "model.bin").is_file():
                    return cand
            except Exception:
                pass
        # Tìm snapshot mới nhất có model.bin
        snaps = [d for d in snapshots_dir.iterdir() if d.is_dir()]
        snaps.sort(key=lambda d: d.stat().st_mtime, reverse=True)
        for s in snaps:
            if (s / "model.bin").is_file():
                return s

    # 3. Tìm đệ quy 2 cấp nếu người dùng giải nén lồng thêm 1 thư mục
    for mb in p.rglob("model.bin"):
        if mb.is_file():
            return mb.parent

    return p


def infer_whisper_official_spec(model_dir_or_name: str | Path) -> tuple[str, dict[str, Any]]:
    """Ánh xạ tên thư mục hoặc tên model sang cấu hình chính thức (repo_id + file bắt buộc)."""
    raw_name = Path(model_dir_or_name).name.lower().strip()
    if raw_name in WHISPER_OFFICIAL_REPOS:
        return raw_name, WHISPER_OFFICIAL_REPOS[raw_name]

    # Xử lý tên Hugging Face cache `models--Systran--faster-whisper-small`
    norm = raw_name.replace("models--systran--", "").replace("models--", "")
    if norm in WHISPER_OFFICIAL_REPOS:
        return norm, WHISPER_OFFICIAL_REPOS[norm]

    if "turbo" in raw_name:
        return "whisper-large-v3-turbo", WHISPER_OFFICIAL_REPOS["whisper-large-v3-turbo"]
    if "kotoba" in raw_name:
        return "kotoba-whisper-v2", WHISPER_OFFICIAL_REPOS["kotoba-whisper-v2"]
    if "large-v3" in raw_name or "large_v3" in raw_name:
        return "faster-whisper-large-v3", WHISPER_OFFICIAL_REPOS["faster-whisper-large-v3"]
    if "medium" in raw_name:
        return "faster-whisper-medium", WHISPER_OFFICIAL_REPOS["faster-whisper-medium"]
    if "small" in raw_name:
        return "faster-whisper-small", WHISPER_OFFICIAL_REPOS["faster-whisper-small"]
    if "base" in raw_name:
        return "faster-whisper-base", WHISPER_OFFICIAL_REPOS["faster-whisper-base"]
    if "tiny" in raw_name:
        return "faster-whisper-tiny", WHISPER_OFFICIAL_REPOS["faster-whisper-tiny"]

    return raw_name, {
        "repo_id": "",
        "required_files": ["model.bin", "config.json", "tokenizer.json"],
        "optional_files": [],
    }


class ModelValidator:
    """Kiểm định toàn vẹn model AI trước khi khởi tạo backend (không đánh dấu Sẵn sàng khi thiếu vocabulary/config)."""

    def __init__(self, logs_dir: Path | None = None) -> None:
        self.logs_dir = Path(logs_dir or "logs")

    def validate_whisper_dir(self, model_dir: str | Path) -> ModelValidationReport:
        orig_p = Path(model_dir)
        resolved = resolve_hf_snapshot_dir(orig_p)
        model_key, spec = infer_whisper_official_spec(orig_p)
        repo_id = str(spec.get("repo_id") or "")

        if not resolved.exists() or not resolved.is_dir():
            return ModelValidationReport(
                valid=False,
                model_name=orig_p.name or str(orig_p),
                model_dir=str(orig_p),
                resolved_dir=str(resolved),
                repo_id=repo_id,
                missing_files=list(spec.get("required_files") or []),
                reason=f"Không tìm thấy thư mục model tại: {orig_p}",
                suggested_fix="Nhấn 'Tải lại model' để tự động tải đầy đủ bộ tệp từ Hugging Face.",
            )

        # Kiểm tra quyền đọc thư mục
        if not os.access(str(resolved), os.R_OK):
            return ModelValidationReport(
                valid=False,
                model_name=orig_p.name,
                model_dir=str(orig_p),
                resolved_dir=str(resolved),
                repo_id=repo_id,
                reason=f"Không có quyền đọc thư mục model: {resolved}",
                suggested_fix="Kiểm tra quyền truy cập thư mục hoặc chuyển thư mục lưu model sang ổ đĩa khác.",
            )

        missing: list[str] = []
        corrupted: list[str] = []
        partial: list[str] = [f.name for f in resolved.glob("*.part")]

        # 1. Kiểm tra model.bin
        mb = resolved / "model.bin"
        if not mb.is_file():
            missing.append("model.bin")
        else:
            sz = mb.stat().st_size
            if sz == 0:
                corrupted.append("model.bin (file rỗng 0 byte)")
            elif sz < 512 * 1024:
                corrupted.append(f"model.bin (dung lượng bất thường: {sz} byte — có thể tải dở)")
            elif _looks_like_html(mb):
                corrupted.append("model.bin (tải nhầm trang HTML lỗi)")

        # 2. Kiểm tra config.json & tokenizer.json
        for jf_name in ("config.json", "tokenizer.json"):
            jf = resolved / jf_name
            if not jf.is_file():
                missing.append(jf_name)
            else:
                ok_j, j_err = _is_valid_json_file(jf)
                if not ok_j:
                    corrupted.append(f"{jf_name} ({j_err})")

        # 3. Kiểm tra từ vựng (vocabulary.txt hoặc vocabulary.json theo đúng model — KHÔNG đổi tên, KHÔNG tạo giả!)
        req_files = list(spec.get("required_files") or [])
        has_vtxt = (resolved / "vocabulary.txt").is_file()
        has_vjson = (resolved / "vocabulary.json").is_file()

        expected_vocab = "vocabulary.json" if "vocabulary.json" in req_files else (
            "vocabulary.txt" if "vocabulary.txt" in req_files else ""
        )

        if not has_vtxt and not has_vjson:
            missing.append(expected_vocab or "vocabulary.txt / vocabulary.json")
        else:
            if has_vjson:
                ok_v, v_err = _is_valid_json_file(resolved / "vocabulary.json")
                if not ok_v:
                    corrupted.append(f"vocabulary.json ({v_err})")
            if has_vtxt:
                vt = resolved / "vocabulary.txt"
                if vt.stat().st_size == 0:
                    corrupted.append("vocabulary.txt (file rỗng 0 byte)")
                elif _looks_like_html(vt):
                    corrupted.append("vocabulary.txt (tải nhầm trang HTML lỗi)")

        if missing or corrupted or partial:
            parts: list[str] = []
            if missing:
                parts.append("Thiếu tệp: " + ", ".join(missing))
            if corrupted:
                parts.append("Tệp lỗi/hỏng: " + ", ".join(corrupted))
            if partial:
                parts.append("Đang tải dở: " + ", ".join(partial))
            reason = (
                f"Model '{orig_p.name}' không thể nạp từ vựng/cấu hình — " + " · ".join(parts)
            )
            fix = (
                f"Nhấn 'Tự động sửa lỗi' để tải bổ sung đúng tệp còn thiếu từ nguồn chính thức ({repo_id})."
                if repo_id
                else "Nhấn 'Tải lại model' hoặc chọn model Whisper khác đã đầy đủ tệp."
            )
            _append_log(self.logs_dir, "model_error.log", f"VALIDATE FAIL [{orig_p.name}] dir={resolved} | {reason}")
            return ModelValidationReport(
                valid=False,
                model_name=orig_p.name,
                model_dir=str(orig_p),
                resolved_dir=str(resolved),
                repo_id=repo_id,
                missing_files=missing,
                corrupted_files=corrupted,
                partial_files=partial,
                reason=reason,
                suggested_fix=fix,
            )

        return ModelValidationReport(
            valid=True,
            model_name=orig_p.name,
            model_dir=str(orig_p),
            resolved_dir=str(resolved),
            repo_id=repo_id,
            reason="Model đầy đủ dữ liệu và hợp lệ.",
        )


class AutoRepairModel:
    """Tự động sửa chữa model Whisper bị thiếu vocabulary/config bằng cách tải đúng tệp từ nguồn chính thức."""

    def __init__(self, logs_dir: Path | None = None) -> None:
        self.logs_dir = Path(logs_dir or "logs")
        self.validator = ModelValidator(logs_dir=self.logs_dir)

    def repair_whisper_model(
        self,
        report: ModelValidationReport,
        *,
        full_redownload: bool = False,
        verify_load: bool = True,
        on_progress: Callable[[int, str], None] | None = None,
    ) -> tuple[bool, str, ModelValidationReport]:
        def _prog(pct: int, msg: str) -> None:
            if on_progress is not None:
                on_progress(pct, msg)

        target_dir = Path(report.resolved_dir or report.model_dir)
        model_key, spec = infer_whisper_official_spec(target_dir)
        repo_id = report.repo_id or str(spec.get("repo_id") or "")
        if not repo_id:
            msg = f"Không xác định được nguồn tải chính thức cho model '{report.model_name}'."
            _append_log(self.logs_dir, "model_repair.log", f"ABORT: {msg}")
            return False, msg, report

        _append_log(
            self.logs_dir,
            "model_repair.log",
            f"START repair model={report.model_name} repo={repo_id} full={full_redownload} missing={report.missing_files}",
        )
        _prog(8, f"Đang kiểm tra nguồn chính thức {repo_id}...")

        target_dir.mkdir(parents=True, exist_ok=True)
        # Xác định danh sách file cần tải bổ sung
        files_to_fetch: list[str] = []
        if full_redownload:
            files_to_fetch = list(spec.get("required_files") or []) + list(spec.get("optional_files") or [])
        else:
            for mf in report.missing_files:
                if "/" in mf:
                    # Fallback thông minh theo spec của model
                    for rf in spec.get("required_files") or []:
                        if rf.startswith("vocabulary."):
                            files_to_fetch.append(rf)
                else:
                    files_to_fetch.append(mf)
            for cf in report.corrupted_files:
                fname = cf.split(" ", 1)[0].strip()
                if fname and fname not in files_to_fetch:
                    files_to_fetch.append(fname)
            # Thêm file optional cấu hình nếu thiếu (như preprocessor_config.json cho large-v3)
            for opt in spec.get("optional_files") or []:
                if not (target_dir / opt).is_file() and opt not in files_to_fetch:
                    files_to_fetch.append(opt)

        # Khử trùng lặp giữ nguyên thứ tự
        dedup_files: list[str] = []
        for f in files_to_fetch:
            if f not in dedup_files:
                dedup_files.append(f)

        if not dedup_files:
            recheck = self.validator.validate_whisper_dir(target_dir)
            return recheck.valid, recheck.reason, recheck

        ssl_ctx = ssl.create_default_context()
        for idx, fname in enumerate(dedup_files):
            base_pct = 15 + int((idx / max(1, len(dedup_files))) * 65)
            url = f"https://huggingface.co/{repo_id}/resolve/main/{fname}"
            dst = target_dir / fname
            tmp = target_dir / f".{fname}.repair.tmp"
            _prog(base_pct, f"Đang tải tệp '{fname}' từ {repo_id}...")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "Demo98-VietSub-AutoRepair/2.4"})
                with urllib.request.urlopen(req, timeout=30, context=ssl_ctx) as resp:
                    if getattr(resp, "status", 200) != 200:
                        raise RuntimeError(f"HTTP {resp.status}")
                    with tmp.open("wb") as out_fh:
                        while True:
                            chunk = resp.read(262144)
                            if not chunk:
                                break
                            out_fh.write(chunk)

                # Xác minh không phải file rỗng hoặc trang HTML lỗi
                if tmp.stat().st_size == 0 or _looks_like_html(tmp):
                    tmp.unlink(missing_ok=True)
                    raise RuntimeError(f"Tệp '{fname}' tải về không hợp lệ (rỗng hoặc HTML).")
                if fname.endswith(".json"):
                    ok_j, j_err = _is_valid_json_file(tmp)
                    if not ok_j:
                        tmp.unlink(missing_ok=True)
                        raise RuntimeError(f"Tệp '{fname}' lỗi JSON: {j_err}")

                shutil.move(str(tmp), str(dst))
                _append_log(self.logs_dir, "model_repair.log", f"FETCHED {fname} ({dst.stat().st_size} bytes) -> {dst}")
            except urllib.error.HTTPError as he:
                tmp.unlink(missing_ok=True)
                # File optional 404 thì bỏ qua êm
                if he.code == 404 and fname in (spec.get("optional_files") or []):
                    continue
                msg = f"Không thể tải '{fname}' từ {repo_id} (HTTP {he.code})."
                _append_log(self.logs_dir, "model_repair.log", f"FAIL {msg}")
                return False, msg, report
            except Exception as exc:
                tmp.unlink(missing_ok=True)
                msg = f"Lỗi mạng khi tải '{fname}': {exc}"
                _append_log(self.logs_dir, "model_repair.log", f"FAIL {msg}")
                return False, msg, report

        # Xóa file .part dở nếu đã tải xong
        for pf in target_dir.glob("*.part"):
            pf.unlink(missing_ok=True)

        _prog(85, "Đang kiểm tra tính toàn vẹn của toàn bộ tệp model...")
        recheck = self.validator.validate_whisper_dir(target_dir)
        if not recheck.valid:
            _append_log(self.logs_dir, "model_repair.log", f"RECHECK FAIL: {recheck.reason}")
            return False, recheck.reason, recheck

        # Bước 6–7: Khởi tạo thử Faster-Whisper để chắc chắn 100% không còn lỗi vocabulary!
        if verify_load:
            _prog(92, "Đang khởi tạo thử model Whisper để xác minh...")
            try:
                from faster_whisper import WhisperModel  # type: ignore

                _m = WhisperModel(str(target_dir), device="cpu", compute_type="int8")
                del _m
            except Exception as exc:
                msg = f"Đã tải tệp nhưng khởi tạo thử Whisper thất bại: {exc}"
                _append_log(self.logs_dir, "model_repair.log", f"LOAD FAIL: {msg}")
                return False, msg, recheck

        _prog(100, f"Đã sửa lỗi và xác minh thành công model '{report.model_name}'!")
        _append_log(self.logs_dir, "model_repair.log", f"SUCCESS model={report.model_name} dir={target_dir}")
        return True, f"Đã tự động tải bổ sung và xác minh thành công model '{report.model_name}'.", recheck
