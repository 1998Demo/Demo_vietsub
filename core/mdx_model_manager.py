from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Các thư mục chuẩn theo kiến trúc AI Audio
ARCH_SUBDIRS: tuple[str, ...] = (
    "MDX-Net",
    "MDX23C",
    "RoFormer",
    "MelBand",
    "SCNet",
    "Bandit",
    "Demucs",
    "VR",
)

CONFIG_SUBDIRS: tuple[str, ...] = (
    "mdx23c",
    "roformer",
    "scnet",
    "bandit",
)

MODEL_FILE_EXTS: set[str] = {".onnx", ".ckpt", ".pth", ".th", ".safetensors"}

UVR_TAIL_HASH_BYTES = 10000 * 1024  # Chuẩn UVR5: MD5 của 10MB cuối cùng file model


def compute_uvr_model_hash(model_path: Path) -> tuple[str, str]:
    """Tính mã nhận diện model chuẩn UVR5 (tail-10MB MD5) và full-file MD5 dự phòng."""
    p = Path(model_path)
    if not p.is_file():
        return "", ""
    sz = p.stat().st_size
    with p.open("rb") as fh:
        if sz > UVR_TAIL_HASH_BYTES:
            fh.seek(-UVR_TAIL_HASH_BYTES, os.SEEK_END)
        tail_md5 = hashlib.md5(fh.read()).hexdigest()

    # Full MD5 theo từng khối 1MB để không tốn RAM
    h_full = hashlib.md5()
    with p.open("rb") as fh:
        while True:
            blk = fh.read(1048576)
            if not blk:
                break
            h_full.update(blk)
    return tail_md5, h_full.hexdigest()


@dataclass
class YAMLInspectionResult:
    """Kết quả kiểm tra file cấu hình YAML cho các model MDX23C / RoFormer / SCNet / Bandit."""

    yaml_name: str
    exists: bool
    resolved_path: Path | None = None
    valid: bool = False
    sample_rate: int = 44100
    num_channels: int = 2
    chunk_size: int = 0
    stems: list[str] = field(default_factory=list)
    error: str = ""


def _safe_load_yaml(yaml_path: Path) -> dict[str, Any]:
    """Đọc YAML an toàn (ưu tiên PyYAML safe_load, có parser nhẹ dự phòng không eval)."""
    text = yaml_path.read_text(encoding="utf-8", errors="replace")
    if importlib.util.find_spec("yaml") is not None:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
        return data if isinstance(data, dict) else {}

    # Parser tối giản an toàn cho trường hợp chưa cài PyYAML
    out: dict[str, Any] = {}
    cur_section: dict[str, Any] = out
    for raw in text.splitlines():
        ln = raw.split("#", 1)[0].rstrip()
        if not ln.strip():
            continue
        indent = len(ln) - len(ln.lstrip())
        if ":" in ln:
            k, v = ln.strip().split(":", 1)
            k = k.strip()
            v = v.strip()
            if indent == 0 and not v:
                out[k] = {}
                cur_section = out[k]
            elif indent == 0:
                out[k] = v.strip("'\"")
                cur_section = out
            else:
                cur_section[k] = v.strip("'\"")
    return out


def validate_yaml_config(yaml_name: str, configs_root: Path) -> YAMLInspectionResult:
    """Kiểm tra tồn tại và tính hợp lệ của file YAML — KHÔNG tự bịa nội dung thiếu."""
    if not yaml_name:
        return YAMLInspectionResult("", False, None, False, error="Không có tên file YAML.")

    found: Path | None = None
    direct = configs_root / yaml_name
    if direct.is_file():
        found = direct
    else:
        for cand in configs_root.rglob(yaml_name):
            if cand.is_file():
                found = cand
                break

    if found is None:
        return YAMLInspectionResult(
            yaml_name=yaml_name,
            exists=False,
            resolved_path=None,
            valid=False,
            error=f"Thiếu file cấu hình YAML: {yaml_name}",
        )

    try:
        data = _safe_load_yaml(found)
        audio_sec = data.get("audio") if isinstance(data.get("audio"), dict) else {}
        train_sec = data.get("training") if isinstance(data.get("training"), dict) else {}
        sr = int(audio_sec.get("sample_rate") or data.get("sample_rate") or 44100)
        ch = int(audio_sec.get("num_channels") or data.get("num_channels") or 2)
        chunk = int(audio_sec.get("chunk_size") or data.get("chunk_size") or 0)
        stems_raw = train_sec.get("instruments") or data.get("instruments") or data.get("stems") or []
        stems = [str(x) for x in stems_raw] if isinstance(stems_raw, list) else []
        return YAMLInspectionResult(
            yaml_name=yaml_name,
            exists=True,
            resolved_path=found,
            valid=True,
            sample_rate=sr,
            num_channels=ch,
            chunk_size=chunk,
            stems=stems,
        )
    except Exception as exc:
        return YAMLInspectionResult(
            yaml_name=yaml_name,
            exists=True,
            resolved_path=found,
            valid=False,
            error=f"Lỗi đọc YAML '{yaml_name}': {exc}",
        )


@dataclass
class MDXModelMetadata:
    """Metadata chuẩn hóa cho từng bản ghi trong mdx_model_data.json."""

    model_hash: str
    display_name: str = ""
    compensate: float = 1.035
    mdx_dim_f_set: int = 0
    mdx_dim_t_set: int = 0
    mdx_n_fft_scale_set: int = 0
    primary_stem: str = "Vocals"
    config_yaml: str = ""
    is_roformer: bool = False
    is_karaoke: bool = False
    model_type: str = ""
    raw_dict: dict[str, Any] = field(default_factory=dict)

    @property
    def is_direct_mdx(self) -> bool:
        return not bool(self.config_yaml) and self.mdx_dim_f_set > 0 and self.mdx_n_fft_scale_set > 0

    @property
    def resolved_dim_t(self) -> int:
        """Chuyển đổi mdx_dim_t_set đúng 1 lần theo chuẩn UVR5 (lũy thừa 2 nếu <= 16, giữ nguyên nếu >= 32)."""
        val = int(self.mdx_dim_t_set or 8)
        if val <= 0:
            return 256
        if val <= 16:
            return 1 << val
        return val

    @property
    def architecture(self) -> str:
        mt = (self.model_type or "").lower()
        yl = (self.config_yaml or "").lower()
        dn = (self.display_name or "").lower()
        if "bandit_v2" in mt or "bandit_v2" in yl or "bandit-v2" in dn:
            return "Bandit v2"
        if "bandit" in mt or "bandit" in yl:
            return "Bandit"
        if "scnet" in mt or "scnet" in yl:
            return "SCNet"
        if "mel_band" in mt or "mel_band" in yl or "melband" in dn:
            return "MelBand-RoFormer"
        if "bs_roformer_v2" in mt or "roformer_v2" in yl:
            return "BS-RoFormer v2"
        if self.is_roformer or "roformer" in mt or "roformer" in yl:
            return "BS-RoFormer"
        if "mdx23c" in mt or "mdx23c" in yl or "8k" in yl:
            return "MDX23C"
        if self.is_direct_mdx:
            return "MDX-Net"
        return "MDX23C" if self.config_yaml else "MDX-Net"

    @property
    def role_category(self) -> str:
        ps = (self.primary_stem or "").lower()
        dn = (self.display_name or "").lower()
        if self.is_karaoke:
            return "karaoke"
        if "reverb" in ps or "echo" in ps or "reverb" in dn:
            return "dereverb"
        if "noise" in ps or "denoise" in dn:
            return "denoise"
        if self.architecture in ("Bandit", "Bandit v2") or "dialogue" in ps or "speech" in ps:
            return "cinematic_dialogue"
        if "instrumental" in ps or "no vocal" in ps or "accompaniment" in ps:
            return "instrumental"
        if "vocal" in ps:
            return "vocals"
        return "multi_stem"

    @property
    def required_backend(self) -> str:
        if self.architecture == "MDX-Net" and not self.config_yaml:
            return "onnxruntime"
        return "audio_separator"

    @classmethod
    def from_raw(cls, key_hash: str, data: dict[str, Any]) -> MDXModelMetadata:
        return cls(
            model_hash=str(key_hash).strip().lower(),
            display_name=str(data.get("display_name") or data.get("name") or f"Model_{str(key_hash)[:8]}"),
            compensate=float(data.get("compensate", 1.035) or 1.035),
            mdx_dim_f_set=int(data.get("mdx_dim_f_set", 0) or 0),
            mdx_dim_t_set=int(data.get("mdx_dim_t_set", 0) or 0),
            mdx_n_fft_scale_set=int(data.get("mdx_n_fft_scale_set", 0) or 0),
            primary_stem=str(data.get("primary_stem") or "Vocals"),
            config_yaml=str(data.get("config_yaml") or ""),
            is_roformer=bool(data.get("is_roformer", False)),
            is_karaoke=bool(data.get("is_karaoke", False)),
            model_type=str(data.get("model_type") or ""),
            raw_dict=dict(data),
        )


@dataclass
class ResolvedModelRecord:
    """Bản ghi tổng hợp (Metadata + File đĩa + YAML + Tương thích Backend) cho AI MODEL CENTER."""

    model_id: str
    name: str
    architecture: str
    primary_stem: str
    role_category: str
    config_yaml: str
    size_mb: float
    install_status: str  # installed | not_installed
    compat_status: str  # ready | missing_yaml | incompatible | unconfigured | not_installed
    compat_label: str
    device_support: str
    local_path: Path | None = None
    metadata: MDXModelMetadata | None = None
    yaml_check: YAMLInspectionResult | None = None
    benchmark_sec: float = 0.0
    vram_mb: float = 0.0
    note: str = ""


class MDXModelConfigManager:
    """Quản lý tập trung mdx_model_data.json, đối chiếu Hash UVR5, kiểm tra YAML & tương thích backend."""

    def __init__(self, models_root: Path | None = None) -> None:
        self.models_root = Path(models_root or Path("models"))
        self.metadata_dir = self.models_root / "metadata"
        self.configs_dir = self.models_root / "configs"
        self.default_mdx_json = self.metadata_dir / "mdx_model_data.json"
        self.user_custom_json = self.metadata_dir / "user_custom_models.json"

        self.ensure_directory_layout()
        self._records_by_hash: dict[str, MDXModelMetadata] = {}
        self._user_overrides: dict[str, MDXModelMetadata] = {}
        self.reload_metadata()

    def ensure_directory_layout(self) -> None:
        self.metadata_dir.mkdir(parents=True, exist_ok=True)
        for d in ARCH_SUBDIRS:
            (self.models_root / d).mkdir(parents=True, exist_ok=True)
        for c in CONFIG_SUBDIRS:
            (self.configs_dir / c).mkdir(parents=True, exist_ok=True)

    def reload_metadata(self, external_mdx_json: Path | None = None) -> dict[str, int]:
        """Đọc metadata gốc (không sửa file gốc) + cấu hình người dùng bổ sung riêng."""
        self._records_by_hash = {}
        src = Path(external_mdx_json) if external_mdx_json else self.default_mdx_json
        if src.is_file():
            raw = json.loads(src.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for hkey, val in raw.items():
                    if isinstance(val, dict):
                        meta = MDXModelMetadata.from_raw(hkey, val)
                        self._records_by_hash[meta.model_hash] = meta

        # Nạp cấu hình người dùng lưu riêng (không ghi đè file gốc)
        self._user_overrides = {}
        if self.user_custom_json.is_file():
            try:
                uraw = json.loads(self.user_custom_json.read_text(encoding="utf-8"))
                if isinstance(uraw, dict):
                    for hkey, val in uraw.items():
                        if isinstance(val, dict):
                            meta = MDXModelMetadata.from_raw(hkey, val)
                            self._user_overrides[meta.model_hash] = meta
            except Exception:
                pass

        return self.get_metadata_stats()

    def import_mdx_model_data_json(self, source_json: Path) -> dict[str, int]:
        """Nạp file mdx_model_data.json do người dùng cung cấp (sao chép vào models/metadata/ không chỉnh sửa nội dung)."""
        src = Path(source_json)
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data:
            raise ValueError("File JSON không đúng định dạng mdx_model_data.json (phải là object map hash -> config).")
        if src.resolve() != self.default_mdx_json.resolve():
            shutil.copy2(src, self.default_mdx_json)
        return self.reload_metadata()

    def save_user_custom_config(self, model_hash: str, config_dict: dict[str, Any]) -> MDXModelMetadata:
        """Lưu cấu hình thủ công của người dùng vào file riêng user_custom_models.json (không sửa file gốc)."""
        h = model_hash.strip().lower()
        existing: dict[str, Any] = {}
        if self.user_custom_json.is_file():
            try:
                existing = json.loads(self.user_custom_json.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing[h] = dict(config_dict)
        self.user_custom_json.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
        meta = MDXModelMetadata.from_raw(h, config_dict)
        self._user_overrides[h] = meta
        return meta

    def get_metadata_stats(self) -> dict[str, int]:
        all_metas = self._merged_metadata()
        direct = sum(1 for m in all_metas.values() if m.is_direct_mdx)
        yaml_refs = [m.config_yaml for m in all_metas.values() if m.config_yaml]
        return {
            "total_records": len(all_metas),
            "direct_mdx_count": direct,
            "yaml_ref_count": len(yaml_refs),
            "unique_yaml_count": len(set(yaml_refs)),
        }

    def _merged_metadata(self) -> dict[str, MDXModelMetadata]:
        out = dict(self._records_by_hash)
        out.update(self._user_overrides)
        return out

    def resolve_file_metadata(self, model_path: Path) -> tuple[str, MDXModelMetadata | None, str]:
        """Tính hash UVR5 (tail-10MB MD5 + full MD5) và đối chiếu với mdx_model_data.json.

        Trả về (hash, metadata | None, thông báo). KHÔNG tự lấy cấu hình của model khác!
        """
        tail_md5, full_md5 = compute_uvr_model_hash(model_path)
        all_metas = self._merged_metadata()
        if tail_md5 in all_metas:
            return tail_md5, all_metas[tail_md5], "Khớp cấu hình theo mã nhận diện UVR5 (10MB cuối)."
        if full_md5 in all_metas:
            return full_md5, all_metas[full_md5], "Khớp cấu hình theo MD5 toàn file."
        return tail_md5, None, "Chưa tìm thấy cấu hình tương thích cho model này."

    def scan_local_model_files(self) -> list[Path]:
        """Quét tất cả file trọng số model trong thư mục models/."""
        found: list[Path] = []
        if not self.models_root.exists():
            return found
        for p in self.models_root.rglob("*"):
            if p.is_file() and p.suffix.lower() in MODEL_FILE_EXTS:
                # Bỏ qua model STT/OCR/Inpaint/Diarization không thuộc nhóm tách âm thanh
                parts_low = [x.lower() for x in p.parts]
                if any(skip in parts_low for skip in ("stt_whisper", "stt_funasr", "ocr", "inpaint", "diarization")):
                    continue
                found.append(p)
        return sorted(found)

    def build_model_center_records(self) -> list[ResolvedModelRecord]:
        """Tổng hợp toàn bộ model trên đĩa + toàn bộ metadata trong mdx_model_data.json cho AI MODEL CENTER."""
        has_ort = importlib.util.find_spec("onnxruntime") is not None
        has_asep = importlib.util.find_spec("audio_separator") is not None
        dev_ort = "CPU"
        if has_ort:
            import onnxruntime as ort

            provs = ort.get_available_providers()
            if "CUDAExecutionProvider" in provs:
                dev_ort = "CUDA + CPU"
            elif "DmlExecutionProvider" in provs:
                dev_ort = "DirectML + CPU"

        all_metas = self._merged_metadata()
        local_files = self.scan_local_model_files()
        matched_hashes: set[str] = set()
        records: list[ResolvedModelRecord] = []

        # 1. Xử lý các file model đang có thật trên đĩa
        for fp in local_files:
            sz_mb = round(fp.stat().st_size / (1024 * 1024), 1)
            # Đặc biệt nhận diện HTDemucs ONNX (không nằm trong mdx_model_data.json)
            if fp.name.lower() == "htdemucs.onnx":
                records.append(
                    ResolvedModelRecord(
                        model_id="htdemucs_onnx",
                        name=fp.name,
                        architecture="Demucs v4",
                        primary_stem="Vocals (4-Stem)",
                        role_category="multi_stem",
                        config_yaml="—",
                        size_mb=sz_mb,
                        install_status="installed",
                        compat_status="ready" if has_ort else "incompatible",
                        compat_label="Sẵn sàng" if has_ort else "Thiếu ONNX Runtime",
                        device_support=dev_ort,
                        local_path=fp,
                        note="Tách 4 track độc lập (Vocals · Drums · Bass · Other)",
                    )
                )
                continue

            mhash, meta, msg = self.resolve_file_metadata(fp)
            if meta is None:
                records.append(
                    ResolvedModelRecord(
                        model_id=mhash[:12] if mhash else fp.stem,
                        name=fp.name,
                        architecture="Không xác định",
                        primary_stem="—",
                        role_category="unconfigured",
                        config_yaml="—",
                        size_mb=sz_mb,
                        install_status="installed",
                        compat_status="unconfigured",
                        compat_label="Chưa có cấu hình",
                        device_support="—",
                        local_path=fp,
                        note="Chưa tìm thấy cấu hình tương thích cho model này.",
                    )
                )
                continue

            matched_hashes.add(meta.model_hash)
            yaml_chk = validate_yaml_config(meta.config_yaml, self.configs_dir) if meta.config_yaml else None
            if meta.required_backend == "onnxruntime":
                if not has_ort:
                    cstat, clbl = "incompatible", "Thiếu ONNX Runtime"
                else:
                    cstat, clbl = "ready", "Sẵn sàng"
                dev = dev_ort
            else:
                if yaml_chk and not yaml_chk.valid:
                    cstat, clbl = "missing_yaml", f"Thiếu YAML ({meta.config_yaml})"
                elif not has_asep:
                    cstat, clbl = "incompatible", "Cần PyTorch + audio-separator"
                else:
                    cstat, clbl = "ready", "Sẵn sàng"
                dev = "GPU/CPU (PyTorch)"

            records.append(
                ResolvedModelRecord(
                    model_id=meta.model_hash[:12],
                    name=fp.name,
                    architecture=meta.architecture,
                    primary_stem=meta.primary_stem,
                    role_category=meta.role_category,
                    config_yaml=meta.config_yaml or "Trực tiếp (MDX)",
                    size_mb=sz_mb,
                    install_status="installed",
                    compat_status=cstat,
                    compat_label=clbl,
                    device_support=dev,
                    local_path=fp,
                    metadata=meta,
                    yaml_check=yaml_chk,
                    note=msg,
                )
            )

        # 2. Thêm các bản ghi metadata trong mdx_model_data.json chưa có file trên đĩa
        for hkey, meta in all_metas.items():
            if hkey in matched_hashes:
                continue
            yaml_chk = validate_yaml_config(meta.config_yaml, self.configs_dir) if meta.config_yaml else None
            if meta.required_backend == "audio_separator" and not has_asep:
                clbl = "Chưa cài đặt (cần PyTorch/audio-separator)"
                cstat = "incompatible"
            elif yaml_chk and not yaml_chk.exists:
                clbl = f"Chưa cài đặt · Thiếu {meta.config_yaml}"
                cstat = "not_installed"
            else:
                clbl = "Chưa cài đặt"
                cstat = "not_installed"

            records.append(
                ResolvedModelRecord(
                    model_id=hkey[:12],
                    name=meta.display_name,
                    architecture=meta.architecture,
                    primary_stem=meta.primary_stem,
                    role_category=meta.role_category,
                    config_yaml=meta.config_yaml or "Trực tiếp (MDX)",
                    size_mb=0.0,
                    install_status="not_installed",
                    compat_status=cstat,
                    compat_label=clbl,
                    device_support=dev_ort if meta.required_backend == "onnxruntime" else "GPU/CPU (PyTorch)",
                    local_path=None,
                    metadata=meta,
                    yaml_check=yaml_chk,
                    note=f"FFT={meta.mdx_n_fft_scale_set} · F={meta.mdx_dim_f_set} · T={meta.resolved_dim_t} · comp={meta.compensate}"
                    if meta.is_direct_mdx
                    else f"YAML: {meta.config_yaml}",
                )
            )
        return records
