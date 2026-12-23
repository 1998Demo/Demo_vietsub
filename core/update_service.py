from __future__ import annotations

import json
import platform
import re
import ssl
import time
import traceback
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.online_model_manager import OnlineModelManager

UVR_LIST_KEYS: tuple[str, ...] = (
    "vr_download_list",
    "mdx_download_list",
    "demucs_download_list",
    "mdx23_download_list",
    "mdx23c_download_list",
    "roformer_download_list",
    "other_network_list",
    "other_network_list_new",
    "vr_download_vip_list",
    "demucs_download_vip_list",
)

_SECRET_RE = re.compile(
    r"(?:(api[_-]?key|token|password|authorization)\s*[:=]\s*[^\s,;\"']+|\b(Bearer)\s+[^\s,;\"']+)",
    re.IGNORECASE,
)


def sanitize_log_text(text: str) -> str:
    """Ẩn mọi API Key, token hoặc mật khẩu trước khi ghi ra file log."""
    return _SECRET_RE.sub(lambda m: f"{m.group(1) or m.group(2)}=***REDACTED***", text or "")


def write_structured_log(
    log_filename: str,
    stage: str,
    message: str,
    app_version: str = "2.4.0",
    http_status: int | None = None,
    exc: BaseException | None = None,
    worker_state: str = "running",
) -> Path:
    """Ghi nhật ký có cấu trúc vào logs/update.log, model_update.log, error.log hoặc crash.log."""
    log_dir = Path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / log_filename
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    os_info = f"{platform.system()} {platform.release()} ({platform.machine()})"

    lines = [
        f"[{ts}] v{app_version} | OS={os_info} | Stage={stage} | Worker={worker_state}"
        + (f" | HTTP={http_status}" if http_status is not None else ""),
        f"  Message: {sanitize_log_text(message)}",
    ]
    if exc is not None:
        lines.append(f"  Exception: {type(exc).__name__}: {sanitize_log_text(str(exc))}")
        tb = sanitize_log_text(traceback.format_exc())
        if tb and "NoneType: None" not in tb:
            lines.append("  Traceback:\n" + "\n".join("    " + ln for ln in tb.splitlines()))
    lines.append("")

    try:
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write("\n".join(lines))
    except OSError:
        pass
    return log_path


def ensure_log_files_exist(app_version: str = "2.4.0") -> None:
    log_dir = Path("logs")
    log_dir.mkdir(parents=True, exist_ok=True)
    for fn in ("update.log", "model_update.log", "error.log", "crash.log"):
        p = log_dir / fn
        if not p.exists():
            try:
                p.write_text(f"# Demo98 VietSub v{app_version} — {fn}\n", encoding="utf-8")
            except OSError:
                pass


@dataclass
class SoftwareUpdateCheckResult:
    """Kết quả kiểm tra cập nhật phần mềm Demo98 VietSub (độc lập 100% với UVR)."""

    ok: bool
    status: str  # up_to_date | update_available | network_error | data_error | no_release
    current_version: str
    latest_version: str
    size_text: str = "—"
    changelog: str = ""
    release_url: str = ""
    zip_url: str = ""
    user_message: str = ""
    error_detail: str = ""
    http_status: int | None = None


@dataclass
class ModelCatalogCheckResult:
    """Kết quả kiểm tra danh sách Model AI (độc lập 100% với cập nhật phần mềm)."""

    ok: bool
    total_registry_models: int = 0
    ready_models: int = 0
    available_online_models: int = 0
    mdx_records: int = 0
    vr_records: int = 0
    warnings: list[str] = field(default_factory=list)
    user_message: str = ""
    error_detail: str = ""


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in str(ver or "0").strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    return tuple(nums) if nums else (0,)


def _safe_http_get_json(
    url: str,
    timeout_sec: float = 15.0,
    max_retries: int = 2,
    app_version: str = "2.4.0",
) -> tuple[dict[str, Any] | list[Any] | None, int | None, str, str]:
    """Gọi HTTP GET an toàn có retry (tối đa 2 lần cho lỗi tạm thời), kiểm tra HTTP status & chống HTML."""
    last_status: int | None = None
    last_err = ""
    err_kind = "network_error"

    for attempt in range(max_retries + 1):
        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/vnd.github+json, application/json",
                "User-Agent": f"Demo98-VietSub/{app_version}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                status = int(getattr(resp, "status", 200))
                last_status = status
                if status != 200:
                    last_err = f"Máy chủ trả về HTTP {status}."
                    err_kind = "network_error"
                    if status in (500, 502, 503) and attempt < max_retries:
                        time.sleep(0.8 * (attempt + 1))
                        continue
                    return None, status, err_kind, last_err

                raw_bytes = resp.read(2 * 1024 * 1024)  # giới hạn 2MB an toàn
                text = raw_bytes.decode("utf-8", errors="replace").strip()
                if not text:
                    return None, status, "data_error", "Phản hồi máy chủ rỗng."
                if text.startswith("<!") or "<html" in text[:200].lower():
                    return None, status, "data_error", "Dữ liệu trả về là HTML thay vì JSON."

                data = json.loads(text)
                if not isinstance(data, (dict, list)):
                    return None, status, "data_error", "Cấu trúc JSON cập nhật không hợp lệ."
                return data, status, "ok", ""

        except urllib.error.HTTPError as he:
            last_status = int(he.code)
            last_err = f"Lỗi HTTP {he.code}: {he.reason}"
            if he.code in (403, 404, 429):
                return None, last_status, "http_error", last_err
            if he.code in (500, 502, 503) and attempt < max_retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return None, last_status, "network_error", last_err
        except (ssl.SSLError, urllib.error.URLError, TimeoutError, ConnectionError, OSError) as ne:
            last_err = f"{type(ne).__name__}: {ne}"
            err_kind = "network_error"
            if attempt < max_retries:
                time.sleep(0.8 * (attempt + 1))
                continue
            return None, last_status, err_kind, last_err
        except json.JSONDecodeError as je:
            return None, last_status, "data_error", f"JSONDecodeError: {je}"
        except Exception as exc:
            return None, last_status, "data_error", f"{type(exc).__name__}: {exc}"

    return None, last_status, err_kind, last_err


def check_software_update_safe(
    version_json_path: Path | None = None,
    timeout_sec: float = 10.0,
    max_retries: int = 2,
) -> SoftwareUpdateCheckResult:
    """Kiểm tra cập nhật phần mềm Demo98 VietSub an toàn 100% — KHÔNG BAO GIỜ dùng dữ liệu UVR."""
    vpath = Path(version_json_path or Path("config/version.json"))
    cur_ver = "2.4.0"
    github_repo = ""
    feed_url = ""

    try:
        if vpath.is_file():
            vdata = json.loads(vpath.read_text(encoding="utf-8"))
            if isinstance(vdata, dict):
                cur_ver = str(vdata.get("version") or "2.4.0")
                github_repo = str(vdata.get("github_repo") or "").strip()
                feed_url = str(vdata.get("update_feed_url") or "").strip()
    except Exception as exc:
        write_structured_log("error.log", "read_version_json", f"Lỗi đọc {vpath}", cur_ver, exc=exc)
        return SoftwareUpdateCheckResult(
            ok=False,
            status="data_error",
            current_version=cur_ver,
            latest_version=cur_ver,
            user_message="Dữ liệu cập nhật không hợp lệ.\nPhiên bản hiện tại vẫn có thể tiếp tục sử dụng.",
            error_detail=f"Không đọc được {vpath}: {exc}",
        )

    ensure_log_files_exist(cur_ver)
    write_structured_log("update.log", "start_software_check", f"Bắt đầu kiểm tra phiên bản (hiện tại v{cur_ver})", cur_ver)

    target_url = feed_url if feed_url.startswith("https://") else (
        f"https://api.github.com/repos/{github_repo}/releases/latest" if ("/" in github_repo) else ""
    )
    if not target_url:
        msg = "Bạn đang sử dụng phiên bản mới nhất."
        write_structured_log("update.log", "no_feed", "Chưa cấu hình URL cập nhật riêng.", cur_ver)
        return SoftwareUpdateCheckResult(
            ok=True,
            status="up_to_date",
            current_version=cur_ver,
            latest_version=cur_ver,
            user_message=msg,
        )

    data, http_st, kind, err_txt = _safe_http_get_json(target_url, timeout_sec=timeout_sec, max_retries=max_retries, app_version=cur_ver)

    if http_st == 404 and "api.github.com" in target_url:
        # Kho GitHub chưa publish bản Release nào -> không phải lỗi crash, người dùng đang ở bản mới nhất
        write_structured_log("update.log", "github_no_release", f"Kho {github_repo} chưa có bản Release (HTTP 404).", cur_ver, http_status=404)
        return SoftwareUpdateCheckResult(
            ok=True,
            status="up_to_date",
            current_version=cur_ver,
            latest_version=cur_ver,
            user_message="Bạn đang sử dụng phiên bản mới nhất.",
            http_status=404,
        )

    if data is None or not isinstance(data, dict):
        write_structured_log("error.log", "software_update_check", err_txt, cur_ver, http_status=http_st)
        write_structured_log("update.log", "software_update_failed", err_txt, cur_ver, http_status=http_st)
        if kind == "data_error":
            return SoftwareUpdateCheckResult(
                ok=False,
                status="data_error",
                current_version=cur_ver,
                latest_version=cur_ver,
                user_message="Dữ liệu cập nhật không hợp lệ.\nPhiên bản hiện tại vẫn có thể tiếp tục sử dụng.",
                error_detail=err_txt,
                http_status=http_st,
            )
        return SoftwareUpdateCheckResult(
            ok=False,
            status="network_error",
            current_version=cur_ver,
            latest_version=cur_ver,
            user_message="Không thể kết nối máy chủ cập nhật.\nVui lòng kiểm tra kết nối Internet và thử lại.",
            error_detail=err_txt,
            http_status=http_st,
        )

    # Trích xuất phiên bản mới an toàn (bỏ qua mọi trường UVR như roll_back_win_url)
    latest_ver = str(data.get("tag_name") or data.get("version") or cur_ver).strip().lstrip("vV")
    changelog = str(data.get("body") or data.get("changelog") or "").strip()
    release_url = str(data.get("html_url") or "").strip()
    zip_url = ""
    size_bytes = 0
    assets = data.get("assets")
    if isinstance(assets, list):
        for a in assets:
            if not isinstance(a, dict):
                continue
            aname = str(a.get("name") or "").lower()
            if aname.endswith(".zip"):
                zip_url = str(a.get("browser_download_url") or "")
                size_bytes = int(a.get("size") or 0)
                break
    if not zip_url and isinstance(data.get("zipball_url"), str):
        zip_url = str(data["zipball_url"])

    size_txt = f"{size_bytes / (1024 * 1024):.1f} MB" if size_bytes > 0 else "—"
    has_new = _parse_version_tuple(latest_ver) > _parse_version_tuple(cur_ver)

    write_structured_log(
        "update.log",
        "software_check_done",
        f"current=v{cur_ver}, latest=v{latest_ver}, has_update={has_new}",
        cur_ver,
        http_status=http_st,
    )
    return SoftwareUpdateCheckResult(
        ok=True,
        status="update_available" if has_new else "up_to_date",
        current_version=cur_ver,
        latest_version=latest_ver,
        size_text=size_txt,
        changelog=changelog,
        release_url=release_url,
        zip_url=zip_url,
        user_message="Đã tìm thấy phiên bản mới." if has_new else "Bạn đang sử dụng phiên bản mới nhất.",
        http_status=http_st,
    )


def validate_uvr_json_structure_safe(raw: Any) -> tuple[int, list[str]]:
    """Kiểm tra an toàn cấu trúc JSON UVR — hỗ trợ dict, list rỗng, None, dict lồng nhau, KHÔNG gọi .items() bừa."""
    warnings: list[str] = []
    count = 0
    if not isinstance(raw, dict):
        return 0, ["Dữ liệu UVR JSON không phải kiểu object (dict)."]
    for key in UVR_LIST_KEYS:
        val = raw.get(key)
        if val is None or val == []:
            continue
        if isinstance(val, list):
            count += len(val)
        elif isinstance(val, dict):
            count += len(val)
        else:
            warnings.append(f"Trường '{key}' có kiểu không mong đợi ({type(val).__name__}), đã bỏ qua an toàn.")
    return count, warnings


def check_model_catalog_update_safe(models_root: Path, app_version: str = "2.4.0") -> ModelCatalogCheckResult:
    """Kiểm tra danh sách Model AI cục bộ + metadata MDX/VR độc lập hoàn toàn với cập nhật phần mềm."""
    ensure_log_files_exist(app_version)
    warnings: list[str] = []
    try:
        omgr = OnlineModelManager(models_root=models_root)
        statuses = omgr.list_statuses()
        ready_cnt = sum(1 for s in statuses if s.status_code == "ready")
        online_cnt = sum(1 for s in statuses if s.status_code == "not_installed" and s.item.download_url)

        mdx_cnt = 0
        vr_cnt = 0
        try:
            from core.mdx_model_manager import MDXModelConfigManager

            mdx_cnt = MDXModelConfigManager(models_root).get_metadata_stats().get("total_records", 0)
        except Exception as exc:
            warnings.append(f"Lỗi đọc mdx_model_data.json: {exc}")
            write_structured_log("model_update.log", "mdx_metadata", str(exc), app_version, exc=exc)

        try:
            from core.vr_model_manager import VRModelConfigManager

            vr_cnt = VRModelConfigManager(models_root).get_stats().get("total_vr_records", 0)
        except Exception as exc:
            warnings.append(f"Lỗi đọc vr_model_data.json: {exc}")
            write_structured_log("model_update.log", "vr_metadata", str(exc), app_version, exc=exc)

        uvr_cat = Path("config/uvr_models_catalog.json")
        if uvr_cat.is_file():
            try:
                raw_uvr = json.loads(uvr_cat.read_text(encoding="utf-8"))
                _, uvr_warns = validate_uvr_json_structure_safe(raw_uvr)
                warnings.extend(uvr_warns)
            except Exception as exc:
                warnings.append(f"Lỗi đọc uvr_models_catalog.json: {exc}")

        msg = (
            f"Kho Model AI: {ready_cnt} sẵn sàng · {online_cnt} model khả dụng tải trực tuyến "
            f"(MDX: {mdx_cnt} · VR: {vr_cnt})."
        )
        write_structured_log("model_update.log", "model_check_done", msg, app_version)
        return ModelCatalogCheckResult(
            ok=True,
            total_registry_models=len(statuses),
            ready_models=ready_cnt,
            available_online_models=online_cnt,
            mdx_records=mdx_cnt,
            vr_records=vr_cnt,
            warnings=warnings,
            user_message=msg,
        )
    except Exception as exc:
        write_structured_log("error.log", "model_catalog_check", str(exc), app_version, exc=exc)
        write_structured_log("model_update.log", "model_catalog_failed", str(exc), app_version, exc=exc)
        return ModelCatalogCheckResult(
            ok=False,
            user_message="Dữ liệu danh sách Model AI gặp lỗi. Các model đã cài vẫn hoạt động bình thường.",
            error_detail=str(exc),
        )
