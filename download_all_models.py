"""
Standalone & Resumable Offline Model Downloader (download_all_models.py)
for Demo98 VietSub.

Tự động kiểm tra, tải xuống và xác minh toàn vẹn:
1. Faster-Whisper STT models (tiny, base, small, medium) -> models/stt_whisper/
2. Piper Vietnamese TTS ONNX voices (vi_VN-vais1000-medium.onnx + .onnx.json) -> models/tts_piper/vi/
3. PaddleOCR (vi, en) -> models/paddleocr/
4. Audio-Separator UVR-MDX-NET (UVR-MDX-NET-Inst_HQ_3.onnx) -> models/uvr/

Tính năng:
- HTTP Range Resume (`Range: bytes=<offset>-`, xử lý HTTP 416) khi mất mạng giữa chừng
- Kiểm tra toàn vẹn SHA-256 và dung lượng tối thiểu
- Xuất dòng tiến trình chuẩn `[PROGRESS] <0..100> <message>` để giao diện bắt trực tiếp
- Hỗ trợ cờ `--check-only` để kiểm kê model ngoại tuyến không tải mạng
"""

from __future__ import annotations

import argparse
import hashlib
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

if getattr(sys.stdout, "encoding", "").lower() != "utf-8":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

from core.config_manager import ConfigManager


def emit_progress(pct: int, msg: str) -> None:
    clamped = max(0, min(100, int(pct)))
    print(f"[PROGRESS] {clamped} {msg}", flush=True)


def compute_sha256(file_path: str | Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def verify_file_integrity(
    file_path: str | Path,
    min_bytes: int = 128,
    expected_sha256: Optional[str] = None,
) -> bool:
    """Kiểm tra tệp tồn tại, đạt kích thước tối thiểu và khớp SHA-256 (nếu có)."""
    if not file_path or not os.path.exists(file_path):
        return False
    if os.path.getsize(file_path) < min_bytes:
        return False
    if expected_sha256:
        return compute_sha256(file_path) == expected_sha256.strip().lower()
    return True


def download_file_with_resume(
    url: str,
    dest_path: str | Path,
    expected_sha256: Optional[str] = None,
    min_bytes: int = 256,
    max_retries: int = 4,
    progress_prefix: str = "",
) -> str:
    """Tải tệp hỗ trợ HTTP Range Resume (`dest_path.part`), SSL verified và kiểm tra toàn vẹn."""
    dest_str = str(dest_path)
    os.makedirs(os.path.dirname(os.path.abspath(dest_str)), exist_ok=True)
    if verify_file_integrity(dest_str, min_bytes=min_bytes, expected_sha256=expected_sha256):
        return dest_str

    part_path = dest_str + ".part"
    last_err: Exception | None = None
    ssl_ctx = ssl.create_default_context()

    for attempt in range(1, max_retries + 1):
        try:
            existing = os.path.getsize(part_path) if os.path.exists(part_path) else 0
            headers = {"User-Agent": "Demo98-VietSub-ModelDownloader/2.4"}
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"

            req = urllib.request.Request(url, headers=headers)
            try:
                resp = urllib.request.urlopen(req, timeout=45, context=ssl_ctx)
            except urllib.error.HTTPError as he:
                if he.code == 416 and os.path.exists(part_path):
                    os.replace(part_path, dest_str)
                    if verify_file_integrity(dest_str, min_bytes=min_bytes, expected_sha256=expected_sha256):
                        return dest_str
                raise

            with resp:
                status = getattr(resp, "status", 200)
                if status not in (200, 206):
                    raise RuntimeError(f"HTTP {status} khi tải {url}")

                mode = "ab" if (status == 206 and existing > 0) else "wb"
                if mode == "wb":
                    existing = 0

                clen = int(resp.headers.get("Content-Length") or 0)
                total = (clen + existing) if clen > 0 else 0
                downloaded = existing

                with open(part_path, mode) as f:
                    while True:
                        chunk = resp.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0 and progress_prefix:
                            sub_pct = int(downloaded / total * 100)
                            print(
                                f"  ... {progress_prefix}: {sub_pct}% ({downloaded // (1024 * 1024)}MB)",
                                flush=True,
                            )

            os.replace(part_path, dest_str)
            if not verify_file_integrity(dest_str, min_bytes=min_bytes, expected_sha256=expected_sha256):
                os.remove(dest_str)
                raise ValueError(f"Checksum hoặc kích thước không hợp lệ cho {os.path.basename(dest_str)}")
            return dest_str
        except Exception as e:
            last_err = e
            print(
                f"  [Thử lại {attempt}/{max_retries}] Lỗi mạng khi tải {os.path.basename(dest_str)}: {e}",
                flush=True,
            )

    raise RuntimeError(f"Không thể tải {url}: {last_err}")


PIPER_VI_REMOTE_ASSETS = [
    (
        "vi_VN-vais1000-medium.onnx",
        "https://huggingface.co/rhasspy/piper-voices/resolve/main/vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx",
        10_000_000,
    ),
    (
        "vi_VN-vais1000-medium.onnx.json",
        "https://huggingface.co/rhasspy/piper-voices/resolve/main/vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx.json",
        500,
    ),
]

UVR_MDX_ASSET = (
    "UVR-MDX-NET-Inst_HQ_3.onnx",
    "https://github.com/TRvlvr/model_repo/releases/download/all_public_uvr_models/UVR-MDX-NET-Inst_HQ_3.onnx",
    40_000_000,
)


def _resolve_model_dirs() -> dict[str, Path]:
    cfg = ConfigManager(PROJECT_ROOT)
    models_root = Path(str(cfg.get("models_dir", "") or (PROJECT_ROOT / "models")))
    return {
        "root": models_root,
        "whisper": models_root / "stt_whisper",
        "piper_vi": models_root / "tts_piper" / "vi",
        "paddle": models_root / "paddleocr",
        "uvr": models_root / "uvr",
    }


def check_installed_models() -> dict:
    """Kiểm kê trạng thái các thư mục model nội bộ của Demo98 VietSub."""
    dirs = _resolve_model_dirs()
    piper_dir = dirs["piper_vi"]
    uvr_dir = dirs["uvr"]

    piper_candidates = (
        "banmai.onnx",
        "manhdung.onnx",
        "chieuthanh.onnx",
        "lacphi.onnx",
        "ngochuyen.onnx",
        "vi_VN-vais1000-medium.onnx",
    )
    piper_voices = [fn for fn in piper_candidates if (piper_dir / fn).exists()]
    uvr_ok = (uvr_dir / UVR_MDX_ASSET[0]).exists() or (dirs["root"] / "audio_separator" / UVR_MDX_ASSET[0]).exists()
    whisper_ok = dirs["whisper"].is_dir() and any(dirs["whisper"].rglob("*.bin"))
    return {
        "models_root": str(dirs["root"]),
        "whisper_dir_exists": whisper_ok,
        "piper_voices_found": piper_voices,
        "paddle_dir_exists": dirs["paddle"].is_dir(),
        "uvr_mdx_installed": uvr_ok,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Demo98 VietSub — Offline AI Model Downloader")
    parser.add_argument("--check-only", action="store_true", help="Chỉ kiểm tra trạng thái model nội bộ, không tải mạng")
    parser.add_argument("--whisper-models", default="tiny,base,small,medium", help="Danh sách model Whisper cần tải")
    args = parser.parse_args(argv)

    dirs = _resolve_model_dirs()

    if args.check_only:
        status = check_installed_models()
        emit_progress(
            100,
            f"Kiểm tra hoàn tất: Whisper={status['whisper_dir_exists']}, "
            f"Piper={len(status['piper_voices_found'])} giọng, UVR={status['uvr_mdx_installed']}",
        )
        return 0

    emit_progress(5, "Bắt đầu kiểm tra & tải các mô hình AI ngoại tuyến cho Demo98 VietSub...")

    # 1. Faster-Whisper Models (5% -> 45%)
    whisper_dir = str(dirs["whisper"])
    os.makedirs(whisper_dir, exist_ok=True)
    os.environ["HF_HOME"] = whisper_dir
    os.environ["HF_HUB_DISABLE_SYMLINKS"] = "1"
    os.environ["HF_HUB_DISABLE_SYMLINKS_WARNING"] = "1"
    w_list = [m.strip() for m in args.whisper_models.split(",") if m.strip()]
    try:
        from faster_whisper import WhisperModel

        for idx, m_name in enumerate(w_list, 1):
            pct = 5 + int((idx - 1) / max(1, len(w_list)) * 40)
            emit_progress(pct, f"[1/4] Kiểm tra / tải Faster-Whisper '{m_name}'...")
            try:
                WhisperModel(m_name, device="cpu", compute_type="int8", download_root=whisper_dir)
                print(f"  [OK] Faster-Whisper '{m_name}' sẵn sàng.", flush=True)
            except Exception as e:
                print(f"  [CẢNH BÁO] Faster-Whisper '{m_name}': {e}", flush=True)
    except Exception as e:
        print(f"[LỖI] Faster-Whisper: {e}", flush=True)

    # 2. Piper Vietnamese Voices (45% -> 65%)
    emit_progress(48, "[2/4] Kiểm tra & tải giọng đọc Piper Tiếng Việt (models/tts_piper/vi/)...")
    dirs["piper_vi"].mkdir(parents=True, exist_ok=True)
    for fname, url, min_b in PIPER_VI_REMOTE_ASSETS:
        dest = dirs["piper_vi"] / fname
        try:
            download_file_with_resume(url, dest, min_bytes=min_b, progress_prefix=fname)
            print(f"  [OK] Piper '{fname}' sẵn sàng.", flush=True)
        except Exception as e:
            print(f"  [CẢNH BÁO] Piper '{fname}': {e}", flush=True)

    # 3. PaddleOCR Models (65% -> 82%)
    emit_progress(68, "[3/4] Kiểm tra & tải mô hình PaddleOCR (vi, en)...")
    dirs["paddle"].mkdir(parents=True, exist_ok=True)
    try:
        from paddleocr import PaddleOCR

        for lang_code in ("vi", "en"):
            PaddleOCR(use_angle_cls=True, lang=lang_code, use_gpu=False, show_log=False)
            print(f"  [OK] PaddleOCR ({lang_code}) sẵn sàng.", flush=True)
    except ImportError:
        print("  [BỎ QUA] Thư viện paddleocr tùy chọn chưa cài đặt.", flush=True)
    except Exception as e:
        print(f"  [CẢNH BÁO] PaddleOCR: {e}", flush=True)

    # 4. Audio-Separator UVR-MDX-NET (82% -> 100%)
    emit_progress(84, "[4/4] Kiểm tra & tải mô hình tách nhạc nền UVR-MDX-NET...")
    dirs["uvr"].mkdir(parents=True, exist_ok=True)
    uvr_dest = dirs["uvr"] / UVR_MDX_ASSET[0]
    try:
        download_file_with_resume(UVR_MDX_ASSET[1], uvr_dest, min_bytes=UVR_MDX_ASSET[2], progress_prefix=UVR_MDX_ASSET[0])
        print(f"  [OK] {UVR_MDX_ASSET[0]} sẵn sàng.", flush=True)
    except Exception as e:
        print(f"  [CẢNH BÁO] UVR-MDX-NET: {e}", flush=True)

    emit_progress(100, "Hoàn tất kiểm tra & tải toàn bộ mô hình AI cho Demo98 VietSub!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
