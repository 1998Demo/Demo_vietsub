from __future__ import annotations

import importlib.util
import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.mdx_model_manager import ResolvedModelRecord, compute_uvr_model_hash

# 13 bộ tham số VR Architecture chuẩn từ vr_model_data.json
KNOWN_VR_MODEL_PARAMS: tuple[str, ...] = (
    "1band_sr32000_hl512",
    "1band_sr33075_hl384",
    "1band_sr44100_hl512",
    "1band_sr44100_hl1024",
    "2band_32000",
    "3band_44100",
    "3band_44100_mid",
    "3band_44100_msb2",
    "4band_44100",
    "4band_v2",
    "4band_v2_sn",
    "4band_v3",
    "4band_v3_sn",
)

# 7 loại primary_stem hợp lệ của VR Architecture
VR_PRIMARY_STEMS: tuple[str, ...] = (
    "Instrumental",
    "Vocals",
    "Noise",
    "No Echo",
    "No Reverb",
    "No Piano",
    "No Woodwinds",
)


@dataclass(frozen=True)
class StemRoutingDecision:
    """Quy tắc định tuyến track đầu ra chuẩn theo primary_stem — cấm đảo track hoặc đưa Noise vào Whisper."""

    primary_stem: str
    whisper_input_track: str  # "primary" | "secondary" | "not_for_speech"
    background_track: str     # "primary" | "secondary" | "none"
    role_category: str        # vocals | instrumental | denoise | dereverb | karaoke | specialized
    allow_default_for_dialogue: bool
    note: str


def resolve_vr_stem_routing(primary_stem: str, is_karaoke: bool = False) -> StemRoutingDecision:
    """Xác định chính xác vai trò từng đầu ra của model VR theo primary_stem."""
    ps = (primary_stem or "").strip()
    ps_low = ps.lower()

    if is_karaoke:
        return StemRoutingDecision(
            primary_stem=ps or "Vocals",
            whisper_input_track="primary" if "vocal" in ps_low else "secondary",
            background_track="secondary" if "vocal" in ps_low else "primary",
            role_category="karaoke",
            allow_default_for_dialogue=False,
            note="Model Karaoke — không dùng mặc định cho phim hội thoại.",
        )
    if ps_low == "noise":
        return StemRoutingDecision(
            primary_stem="Noise",
            whisper_input_track="secondary",  # Secondary = No Noise (giọng sạch); CẤM đưa primary (Noise) vào Whisper!
            background_track="none",
            role_category="denoise",
            allow_default_for_dialogue=False,
            note="primary_stem=Noise: lấy đầu ra sạch (secondary/No Noise) cho Whisper, loại bỏ track nhiễu.",
        )
    if ps_low in ("no echo", "no reverb"):
        return StemRoutingDecision(
            primary_stem=ps,
            whisper_input_track="primary",
            background_track="none",
            role_category="dereverb",
            allow_default_for_dialogue=False,
            note=f"Model khử vang/vọng ({ps}): dùng đầu ra đã làm sạch, không dùng làm model tách giọng chính.",
        )
    if ps_low in ("no piano", "no woodwinds"):
        return StemRoutingDecision(
            primary_stem=ps,
            whisper_input_track="not_for_speech",
            background_track="none",
            role_category="specialized",
            allow_default_for_dialogue=False,
            note=f"Model chuyên biệt ({ps}) — không sử dụng làm mặc định tách lời thoại phim.",
        )
    if ps_low == "instrumental":
        return StemRoutingDecision(
            primary_stem="Instrumental",
            whisper_input_track="secondary",  # Secondary = Vocals
            background_track="primary",       # Primary = Instrumental/Background
            role_category="instrumental",
            allow_default_for_dialogue=True,
            note="primary_stem=Instrumental: primary là nhạc nền/hiệu ứng, secondary là giọng nói.",
        )
    return StemRoutingDecision(
        primary_stem=ps or "Vocals",
        whisper_input_track="primary",
        background_track="secondary",
        role_category="vocals",
        allow_default_for_dialogue=True,
        note="primary_stem=Vocals: primary là giọng nói nhân vật, secondary là nhạc nền/hiệu ứng.",
    )


@dataclass
class VRModelMetadata:
    """Metadata đầy đủ cho 1 bản ghi trong vr_model_data.json."""

    model_hash: str
    display_name: str
    vr_model_param: str
    primary_stem: str = "Vocals"
    nout: int | None = None
    nout_lstm: int | None = None
    is_karaoke: bool = False
    is_bv_model: bool = False
    is_bv_model_rebalanced: bool = False
    raw_dict: dict[str, Any] = field(default_factory=dict)

    @property
    def routing(self) -> StemRoutingDecision:
        return resolve_vr_stem_routing(self.primary_stem, is_karaoke=self.is_karaoke)

    @property
    def param_is_known(self) -> bool:
        return self.vr_model_param in KNOWN_VR_MODEL_PARAMS

    @classmethod
    def from_raw(cls, hkey: str, data: dict[str, Any]) -> VRModelMetadata:
        return cls(
            model_hash=str(hkey).strip().lower(),
            display_name=str(data.get("display_name") or data.get("name") or f"VR_{str(hkey)[:8]}"),
            vr_model_param=str(data.get("vr_model_param") or ""),
            primary_stem=str(data.get("primary_stem") or "Vocals"),
            nout=int(data["nout"]) if data.get("nout") is not None else None,
            nout_lstm=int(data["nout_lstm"]) if data.get("nout_lstm") is not None else None,
            is_karaoke=bool(data.get("is_karaoke", False)),
            is_bv_model=bool(data.get("is_bv_model", False)),
            is_bv_model_rebalanced=bool(data.get("is_bv_model_rebalanced", False)),
            raw_dict=dict(data),
        )


class VRModelConfigManager:
    """Quản lý vr_model_data.json (30 cấu hình VR), kiểm tra 13 bộ vr_model_param & backend tương thích."""

    def __init__(self, models_root: Path | None = None) -> None:
        self.models_root = Path(models_root or Path("models"))
        self.metadata_dir = self.models_root / "metadata"
        self.modelparams_dir = self.models_root / "configs" / "vr_modelparams"
        self.default_vr_json = self.metadata_dir / "vr_model_data.json"
        self.metadata_dir.mkdir(parents=True, exist_ok=True)
        self.modelparams_dir.mkdir(parents=True, exist_ok=True)
        (self.models_root / "VR").mkdir(parents=True, exist_ok=True)

        self._records_by_hash: dict[str, VRModelMetadata] = {}
        self.reload()

    def reload(self, external_json: Path | None = None) -> dict[str, int]:
        self._records_by_hash = {}
        src = Path(external_json) if external_json else self.default_vr_json
        if src.is_file():
            raw = json.loads(src.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for hkey, val in raw.items():
                    if isinstance(val, dict):
                        meta = VRModelMetadata.from_raw(hkey, val)
                        self._records_by_hash[meta.model_hash] = meta
        return self.get_stats()

    def import_vr_model_data_json(self, source_json: Path) -> dict[str, int]:
        src = Path(source_json)
        data = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data:
            raise ValueError("File JSON không đúng định dạng vr_model_data.json.")
        if src.resolve() != self.default_vr_json.resolve():
            shutil.copy2(src, self.default_vr_json)
        return self.reload()

    def get_stats(self) -> dict[str, int]:
        params = {m.vr_model_param for m in self._records_by_hash.values() if m.vr_model_param}
        stems = {m.primary_stem for m in self._records_by_hash.values() if m.primary_stem}
        return {
            "total_vr_records": len(self._records_by_hash),
            "unique_vr_params": len(params),
            "unique_primary_stems": len(stems),
        }

    def find_modelparam_json(self, param_name: str) -> Path | None:
        if not param_name:
            return None
        fname = f"{param_name}.json"
        direct = self.modelparams_dir / fname
        if direct.is_file():
            return direct
        # Kiểm tra tài nguyên của backend audio_separator nếu đã cài
        if importlib.util.find_spec("audio_separator") is not None:
            import audio_separator  # type: ignore

            pkg_root = Path(audio_separator.__file__).resolve().parent
            for cand in pkg_root.rglob(fname):
                if cand.is_file():
                    return cand
        return None

    def build_vr_records(self) -> list[ResolvedModelRecord]:
        has_asep = importlib.util.find_spec("audio_separator") is not None
        has_torch = importlib.util.find_spec("torch") is not None
        backend_ok = has_asep and has_torch

        # Quét file .pth trong models/VR và models/audio_sep/vr
        local_by_hash: dict[str, Path] = {}
        for sub in (self.models_root / "VR", self.models_root / "audio_sep" / "vr"):
            if sub.exists():
                for p in sub.rglob("*.pth"):
                    if p.is_file():
                        t_h, f_h = compute_uvr_model_hash(p)
                        local_by_hash[t_h] = p
                        local_by_hash[f_h] = p

        records: list[ResolvedModelRecord] = []
        for hkey, meta in self._records_by_hash.items():
            lp = local_by_hash.get(hkey)
            mp_file = self.find_modelparam_json(meta.vr_model_param)
            if lp is None:
                ist = "not_installed"
                if not backend_ok:
                    cst, clbl = "incompatible", "Chưa cài đặt (cần PyTorch + audio-separator)"
                else:
                    cst, clbl = "not_installed", "Chưa cài đặt"
                sz_mb = 0.0
            else:
                ist = "installed"
                sz_mb = round(lp.stat().st_size / (1024 * 1024), 1)
                if not backend_ok:
                    cst, clbl = "incompatible", "Cần PyTorch + audio-separator"
                elif mp_file is None:
                    cst, clbl = "missing_yaml", f"Thiếu modelparam ({meta.vr_model_param}.json)"
                else:
                    cst, clbl = "ready", "Sẵn sàng"

            extra = []
            if meta.nout is not None:
                extra.append(f"nout={meta.nout}")
            if meta.nout_lstm is not None:
                extra.append(f"lstm={meta.nout_lstm}")
            if meta.is_bv_model:
                extra.append("BV")
            note = f"{meta.routing.note}" + (f" [{', '.join(extra)}]" if extra else "")

            records.append(
                ResolvedModelRecord(
                    model_id=hkey[:12],
                    name=lp.name if lp else meta.display_name,
                    architecture="VR Architecture",
                    primary_stem=meta.primary_stem,
                    role_category=meta.routing.role_category,
                    config_yaml=f"{meta.vr_model_param}.json" if meta.vr_model_param else "—",
                    size_mb=sz_mb,
                    install_status=ist,
                    compat_status=cst,
                    compat_label=clbl,
                    device_support="CUDA / CPU (PyTorch)",
                    local_path=lp,
                    note=note,
                )
            )
        return records
