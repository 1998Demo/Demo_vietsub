from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.audio_engine import AudioEngine
from core.dubbing.models import (
    CastingPreset,
    DubAudioParams,
    DubExportOptions,
    DubMixConfig,
    DubVoiceProfile,
)
from core.models import CharacterVoiceConfig, Segment, SubtitleDocument, SynthesisOptions
from core.subprocess_utils import no_window_kwargs
from core.subtitle_io import export_subtitle
from core.task_queue import TaskControl
from core.tts_cache import TTSCache
from providers.registry import ProviderNotImplementedError, ProviderRegistry

logger = logging.getLogger(__name__)


def get_audio_sep_model_status(project_root: Path | None = None) -> dict[str, tuple[bool, str]]:
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    demucs = root / "models" / "audio_sep" / "htdemucs-onnx"
    mdx = root / "models" / "audio_sep" / "mdxnet-models"
    has_d = demucs.is_dir() and any(demucs.rglob("*.onnx"))
    has_m = mdx.is_dir() and any(mdx.rglob("*.onnx"))
    return {
        "htdemucs": (has_d, "HTDemucs ONNX (Đã cài đặt)" if has_d else "Chưa cài htdemucs-onnx"),
        "mdxnet": (has_m, "MDX-Net ONNX (Đã cài đặt)" if has_m else "Chưa cài mdxnet-models"),
    }


def get_diarization_model_status(project_root: Path | None = None) -> tuple[bool, str]:
    root = Path(project_root) if project_root else Path(__file__).resolve().parent.parent.parent
    campp = root / "models" / "diarization" / "campp-speaker-onnx"
    pyan = root / "models" / "diarization" / "pyannote-seg3-onnx"
    ok = (campp.is_dir() and any(campp.rglob("*.onnx"))) or (pyan.is_dir() and any(pyan.rglob("*.onnx")))
    return (ok, "Speaker Diarization ONNX (Sẵn sàng)" if ok else "Chưa cài model Diarization")


class VoiceLibraryManager:
    """Quản lý kho giọng đọc thật từ ProviderRegistry (Offline & Online), giọng yêu thích, giọng cá nhân & Preset phân vai."""

    _OFFLINE_PROVIDERS = {"piper", "mock_tts", "local_v1", "local_v2", "vieneu_v3", "omnivoice", "kokoro", "vits_vi", "zerotts"}

    def __init__(self, registry: ProviderRegistry, data_dir: Path | None = None) -> None:
        self.registry = registry
        self.data_dir = Path(data_dir) if data_dir else (Path(__file__).resolve().parent.parent.parent / "data")
        self._fav_file = self.data_dir / "dubbing_favorites.json"
        self._preset_file = self.data_dir / "dubbing_casting_presets.json"
        self._custom_dir = self.data_dir / "custom_voices"
        self._custom_meta = self._custom_dir / "voices.json"

    def load_favorites(self) -> set[str]:
        try:
            if self._fav_file.is_file():
                return set(json.loads(self._fav_file.read_text(encoding="utf-8")))
        except Exception:
            pass
        return set()

    def toggle_favorite(self, unique_key: str) -> bool:
        favs = self.load_favorites()
        if unique_key in favs:
            favs.remove(unique_key)
            state = False
        else:
            favs.add(unique_key)
            state = True
        self._fav_file.parent.mkdir(parents=True, exist_ok=True)
        self._fav_file.write_text(json.dumps(sorted(favs), ensure_ascii=False, indent=2), encoding="utf-8")
        return state

    def list_engine_statuses(self) -> list[dict[str, Any]]:
        """Liệt kê tất cả TTS engine thực tế, tách nhóm Offline / Online và trạng thái khả dụng thật."""
        out: list[dict[str, Any]] = []
        for spec in self.registry.list_specs(kind="tts"):
            is_off = spec.id in self._OFFLINE_PROVIDERS or spec.auth_type in {"local", "none"} and spec.uses_local_gpu
            avail = False
            msg = "Chưa triển khai"
            if spec.implemented:
                try:
                    prov = self.registry.get_tts_provider(spec.id)
                    chk = prov.check_connection()
                    avail = bool(chk.ok)
                    msg = chk.message
                except Exception as exc:
                    msg = str(exc)
            out.append(
                {
                    "id": spec.id,
                    "name": spec.name,
                    "group": "Offline" if is_off else "Online",
                    "implemented": spec.implemented,
                    "available": avail,
                    "status_text": "Sẵn sàng" if avail else msg,
                }
            )
        return out

    _VOICES_CACHE: list[DubVoiceProfile] | None = None
    _VOICES_CACHE_TS: float = 0.0

    def invalidate_voices_cache(self) -> None:
        VoiceLibraryManager._VOICES_CACHE = None
        VoiceLibraryManager._VOICES_CACHE_TS = 0.0

    def list_all_voices(self, force_refresh: bool = False) -> list[DubVoiceProfile]:
        """Tổng hợp toàn bộ giọng đọc thật từ các engine đã cài đặt + giọng cá nhân (có cache 30s tránh quét lặp lúc khởi động)."""
        now = time.monotonic()
        if (
            not force_refresh
            and VoiceLibraryManager._VOICES_CACHE is not None
            and (now - VoiceLibraryManager._VOICES_CACHE_TS) < 30.0
        ):
            return list(VoiceLibraryManager._VOICES_CACHE)
        favs = self.load_favorites()
        profiles: list[DubVoiceProfile] = []

        for spec in self.registry.list_specs(kind="tts", only_implemented=True):
            is_off = spec.id in self._OFFLINE_PROVIDERS
            try:
                prov = self.registry.get_tts_provider(spec.id)
                voices = prov.list_voices()
            except Exception:
                continue
            for v in voices:
                low_name = f"{v.name} {v.id} {v.description}".lower()
                gender = "Nam" if ("nam" in low_name or "male" in low_name or "namminh" in low_name) else "Nữ"
                if "nam" in low_name and "miền nam" in low_name:
                    region = "Miền Nam"
                elif "miền trung" in low_name or "huế" in low_name:
                    region = "Miền Trung"
                elif "miền nam" in low_name or "sài gòn" in low_name or "hoaimy" in low_name:
                    region = "Miền Nam"
                else:
                    region = "Miền Bắc"

                if "trẻ em" in low_name or "child" in low_name:
                    cat = "Giọng trẻ em"
                elif "lớn tuổi" in low_name or "già" in low_name:
                    cat = "Giọng người lớn tuổi"
                elif "review" in low_name:
                    cat = "Giọng review phim"
                elif gender == "Nam":
                    cat = f"Nam {region.lower()}"
                else:
                    cat = f"Nữ {region.lower()}"

                uk = f"{spec.id}::{v.id}"
                profiles.append(
                    DubVoiceProfile(
                        voice_id=v.id,
                        provider_id=spec.id,
                        name=v.name,
                        gender=gender,
                        region=region,
                        category=cat,
                        engine_label=spec.name,
                        is_offline=is_off,
                        available=True,
                        is_favorite=(uk in favs),
                        description=v.description,
                    )
                )

        # Nạp thêm giọng cá nhân đã clone/lưu
        for cv in self.list_custom_voices():
            cv.is_favorite = cv.unique_key in favs
            profiles.append(cv)

        VoiceLibraryManager._VOICES_CACHE = list(profiles)
        VoiceLibraryManager._VOICES_CACHE_TS = time.monotonic()
        return profiles

    # --- Giọng cá nhân (Clone Voice Library) ---
    def list_custom_voices(self) -> list[DubVoiceProfile]:
        if not self._custom_meta.is_file():
            return []
        try:
            items = json.loads(self._custom_meta.read_text(encoding="utf-8"))
        except Exception:
            return []
        out: list[DubVoiceProfile] = []
        for it in items:
            sp = Path(str(it.get("sample_path", "")))
            if not sp.is_file():
                continue
            out.append(
                DubVoiceProfile(
                    voice_id=str(it.get("voice_id", sp.stem)),
                    provider_id=str(it.get("provider_id", "edge_tts")),
                    name=str(it.get("name", sp.stem)),
                    gender=str(it.get("gender", "Tùy chỉnh")),
                    region="Cá nhân",
                    category="Giọng cá nhân",
                    engine_label="Giọng cá nhân (Clone)",
                    is_offline=True,
                    available=True,
                    is_custom=True,
                    sample_path=str(sp),
                    description="Mẫu giọng cá nhân đã xác nhận sự cho phép của chủ giọng.",
                )
            )
        return out

    def save_custom_voice(
        self,
        name: str,
        source_audio: Path,
        audio_engine: AudioEngine,
        trim_start_sec: float = 0.0,
        trim_end_sec: float = 0.0,
        denoise: bool = True,
        owner_consent: bool = False,
    ) -> DubVoiceProfile:
        if not owner_consent:
            raise PermissionError("Bắt buộc xác nhận đã được chủ giọng nói cho phép trước khi lưu mẫu Clone.")
        src = Path(source_audio)
        if not src.is_file():
            raise FileNotFoundError(f"Không tìm thấy tệp mẫu giọng: {src}")

        self._custom_dir.mkdir(parents=True, exist_ok=True)
        safe_id = f"custom_{int(time.time())}"
        dest_wav = self._custom_dir / f"{safe_id}.wav"

        ffmpeg = audio_engine._resolve_ffmpeg()
        if ffmpeg:
            cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error"]
            if trim_start_sec > 0:
                cmd.extend(["-ss", f"{trim_start_sec:.2f}"])
            cmd.extend(["-i", str(src)])
            if trim_end_sec > trim_start_sec:
                cmd.extend(["-t", f"{trim_end_sec - trim_start_sec:.2f}"])
            af_parts = ["aresample=24000", "aformat=channel_layouts=mono"]
            if denoise:
                af_parts.append("highpass=f=80,lowpass=f=11000,afftdn=nf=-25")
            cmd.extend(["-af", ",".join(af_parts), "-c:a", "pcm_s16le", str(dest_wav)])
            res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
            if res.returncode != 0 or not dest_wav.exists():
                shutil.copy2(src, dest_wav)
        else:
            shutil.copy2(src, dest_wav)

        records = []
        if self._custom_meta.is_file():
            try:
                records = json.loads(self._custom_meta.read_text(encoding="utf-8"))
            except Exception:
                records = []
        records.append(
            {
                "voice_id": safe_id,
                "provider_id": "edge_tts",
                "name": name.strip() or safe_id,
                "sample_path": str(dest_wav),
                "owner_consent": True,
                "created_at": time.time(),
            }
        )
        self._custom_meta.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        return self.list_custom_voices()[-1]

    def delete_custom_voice(self, voice_id: str) -> bool:
        if not self._custom_meta.is_file():
            return False
        try:
            records = json.loads(self._custom_meta.read_text(encoding="utf-8"))
        except Exception:
            return False
        kept = []
        removed = False
        for it in records:
            if str(it.get("voice_id")) == voice_id:
                removed = True
                try:
                    Path(str(it.get("sample_path", ""))).unlink(missing_ok=True)
                except Exception:
                    pass
            else:
                kept.append(it)
        if removed:
            self._custom_meta.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
        return removed

    # --- Preset phân vai giữa các tập phim ---
    def list_casting_presets(self) -> list[CastingPreset]:
        if not self._preset_file.is_file():
            return []
        try:
            raw = json.loads(self._preset_file.read_text(encoding="utf-8"))
            return [CastingPreset.from_dict(d) for d in raw]
        except Exception:
            return []

    def save_casting_preset(self, preset: CastingPreset) -> None:
        presets = [p for p in self.list_casting_presets() if p.name != preset.name]
        presets.append(preset)
        self._preset_file.parent.mkdir(parents=True, exist_ok=True)
        self._preset_file.write_text(
            json.dumps([p.to_dict() for p in presets], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def delete_casting_preset(self, name: str) -> bool:
        presets = self.list_casting_presets()
        kept = [p for p in presets if p.name != name]
        if len(kept) == len(presets):
            return False
        self._preset_file.parent.mkdir(parents=True, exist_ok=True)
        self._preset_file.write_text(
            json.dumps([p.to_dict() for p in kept], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return True


@dataclass
class DubBatchStats:
    total: int = 0
    completed: int = 0
    failed: int = 0
    failed_indices: list[int] | None = None
    elapsed_sec: float = 0.0


class SmartDubbingEngine:
    """Engine tạo giọng & Smart Audio Sync (3 chế độ khớp thời gian, chỉnh cao độ/âm lượng/fade, cache & retry)."""

    def __init__(
        self,
        cache: TTSCache,
        audio_engine: AudioEngine,
        speed_min: float = 0.85,
        speed_max: float = 1.25,
        sync_tolerance_ms: int = 120,
    ) -> None:
        self.cache = cache
        self.audio_engine = audio_engine
        self.speed_min = float(speed_min)
        self.speed_max = float(speed_max)
        self.sync_tolerance_ms = max(40, int(sync_tolerance_ms))

    def _apply_audio_fx(
        self,
        src_path: Path,
        dst_path: Path,
        speed: float,
        volume_pct: int,
        pitch_semitones: float,
        fade_in_ms: int,
        fade_out_ms: int,
    ) -> Path:
        """Co giãn thời gian giữ nguyên cao độ (atempo), chỉnh semitone, âm lượng & Fade In/Out bằng FFmpeg."""
        ffmpeg = self.audio_engine._resolve_ffmpeg()
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        needs_transcode = src_path.suffix.lower() != dst_path.suffix.lower()
        needs_fx = (
            needs_transcode
            or abs(speed - 1.0) >= 0.01
            or volume_pct != 100
            or abs(pitch_semitones) >= 0.1
            or fade_in_ms > 0
            or fade_out_ms > 0
        )
        if not needs_fx or not ffmpeg:
            if src_path.resolve() != dst_path.resolve():
                shutil.copy2(src_path, dst_path)
            return dst_path

        filters: list[str] = []
        # Dịch cao độ semitone mà vẫn giữ thời lượng bằng asetrate + atempo bù
        if abs(pitch_semitones) >= 0.1:
            pitch_factor = 2.0 ** (pitch_semitones / 12.0)
            filters.append(f"asetrate=24000*{pitch_factor:.5f},aresample=24000")
            eff_speed = max(0.4, min(2.5, speed / pitch_factor))
        else:
            eff_speed = max(0.4, min(2.5, speed))

        if abs(eff_speed - 1.0) >= 0.01:
            filters.append(self.audio_engine._build_atempo_chain(eff_speed))

        if volume_pct != 100:
            filters.append(f"volume={max(0.0, volume_pct / 100.0):.3f}")

        if fade_in_ms > 0:
            filters.append(f"afade=t=in:st=0:d={fade_in_ms / 1000.0:.3f}")

        dur_ms = self.audio_engine.get_duration_ms(src_path)
        est_dur_s = max(0.05, (dur_ms / 1000.0) / max(0.4, speed))
        if fade_out_ms > 0 and est_dur_s > (fade_out_ms / 1000.0 + 0.02):
            st_out = max(0.0, est_dur_s - fade_out_ms / 1000.0)
            filters.append(f"afade=t=out:st={st_out:.3f}:d={fade_out_ms / 1000.0:.3f}")

        cmd = [
            str(ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_path),
        ]
        if filters:
            cmd.extend(["-af", ",".join(filters)])
        cmd.extend(["-ar", "24000", "-ac", "1", str(dst_path)])
        res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
        if res.returncode == 0 and dst_path.exists():
            return dst_path
        shutil.copy2(src_path, dst_path)
        return dst_path

    def _trim_silence(self, src_path: Path, dst_path: Path) -> Path:
        """Cắt bỏ khoảng lặng thừa đầu/cuối câu của TTS (giảm khựng nhịp và hạn chế tràn khung phụ đề)."""
        ffmpeg = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg or not src_path.is_file():
            return src_path
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        # Cắt khoảng lặng <-42dB ở cả đầu và cuối, giữ lại 20ms lấy hơi tự nhiên
        af = (
            "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-42dB,"
            "areverse,"
            "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-42dB,"
            "areverse"
        )
        cmd = [
            str(ffmpeg),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(src_path),
            "-af",
            af,
            "-ar",
            "24000",
            "-ac",
            "1",
            str(dst_path),
        ]
        res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
        if res.returncode == 0 and dst_path.is_file() and dst_path.stat().st_size > 128:
            if self.audio_engine.get_duration_ms(dst_path) >= 80:
                return dst_path
        return src_path

    def synthesize_line(
        self,
        provider_resolver: Callable[[str], Any],
        segment: Segment,
        voice_cfg: CharacterVoiceConfig,
        params: DubAudioParams,
        output_dir: Path,
        next_start_ms: int | None = None,
        video_duration_ms: int = 0,
        compute_mode: str = "gpu",
        clone_consent_confirmed: bool = False,
        shorten_dubbing_text_fn: Callable[[Segment, int, int], str | None] | None = None,
    ) -> Segment:
        # Tách riêng 3 trường: luôn ưu tiên dubbing_text cho giọng nói, KHÔNG bao giờ cắt bớt translated_text hiển thị!
        text = (getattr(segment, "dubbing_text", "") or segment.translated_text or segment.source_text).strip()
        if not text or not re.search(r"\w", text):
            segment.tts_audio_path = ""
            segment.tts_duration_ms = 0
            segment.duration_warning = ""
            segment.tts_status = "pending"
            return segment

        provider = provider_resolver(voice_cfg.provider_id)
        opts = SynthesisOptions(
            speed=params.speed,
            pitch=params.pitch_semitones,
            compute_mode=compute_mode,
            clone_reference_path=str(voice_cfg.extra_options.get("clone_reference_path", "") or ""),
            clone_consent_confirmed=clone_consent_confirmed,
            extra={"emotion": params.emotion, **voice_cfg.extra_options},
        )
        cache_opts = {
            "speed": round(params.speed, 3),
            "pitch": round(params.pitch_semitones, 2),
            "emotion": params.emotion,
            "clone_ref": opts.clone_reference_path,
        }

        def _synth_text(txt_in: str) -> tuple[Path, int]:
            key = self.cache.compute_key(provider.provider_id, voice_cfg.voice_id, txt_in, cache_opts)
            cached = self.cache.get(key, ext=".wav") or self.cache.get(key, ext=".mp3")
            if cached is None:
                raw_bytes, ext = provider.synthesize(txt_in, voice_cfg.voice_id, opts)
                cached = self.cache.put(key, raw_bytes, ext=ext)
            trimmed_tmp = Path(output_dir) / f"_trim_{segment.index:04d}_{segment.speaker_id}.wav"
            w_src = self._trim_silence(cached, trimmed_tmp)
            return w_src, self.audio_engine.get_duration_ms(w_src)

        work_src, raw_dur_ms = _synth_text(text)
        trimmed_tmp = Path(output_dir) / f"_trim_{segment.index:04d}_{segment.speaker_id}.wav"

        target_ms = segment.target_duration_ms
        # Tính khoảng trống an toàn đến câu kế tiếp (chừa 35ms đệm chống chồng tiếng ngoài chủ đích)
        available_ms = target_ms
        hard_limit_ms: int | None = None
        if next_start_ms is not None and next_start_ms > segment.start_ms:
            hard_limit_ms = max(180, (next_start_ms - segment.start_ms) - 35)
            if next_start_ms > segment.end_ms:
                gap_ms = next_start_ms - segment.end_ms
                if params.sync_mode == "auto_fit":
                    borrow_ms = min(280, int(gap_ms * 0.40))
                    available_ms = min(hard_limit_ms, target_ms + borrow_ms)
                elif params.sync_mode == "natural_voice":
                    borrow_ms = min(500, int(gap_ms * 0.60))
                    available_ms = min(hard_limit_ms, target_ms + borrow_ms)
            else:
                available_ms = min(target_ms, hard_limit_ms) if target_ms > 0 else hard_limit_ms
        elif target_ms > 0:
            available_ms = max(180, target_ms - 25)
        if video_duration_ms > 0 and segment.start_ms < video_duration_ms:
            rem_vid_ms = max(180, (video_duration_ms - segment.start_ms) - 40)
            available_ms = min(available_ms, rem_vid_ms) if available_ms > 0 else rem_vid_ms
            hard_limit_ms = min(hard_limit_ms, rem_vid_ms) if hard_limit_ms is not None else rem_vid_ms

        # LƯỢT 5 (§12): Ưu tiên tối ưu câu chữ (dubbing_text) TRƯỚC khi tăng tốc giọng đọc!
        tol_ms = self.sync_tolerance_ms
        if (
            shorten_dubbing_text_fn is not None
            and available_ms > 0
            and raw_dur_ms > available_ms + tol_ms
            and not getattr(segment, "manual_edited", False)
        ):
            new_dub = shorten_dubbing_text_fn(segment, available_ms, raw_dur_ms)
            if new_dub and new_dub.strip() and new_dub.strip() != text:
                cand_src, cand_dur = _synth_text(new_dub.strip())
                if cand_dur > 0 and cand_dur < raw_dur_ms:
                    work_src, raw_dur_ms = cand_src, cand_dur

        # Hạn chế tăng tốc quá mức gây biến dạng giọng (mặc định tối đa 1.30x tự nhiên, chỉ lên tới 1.45x khi bị chặn cứng)
        effective_max_speed = min(1.45, max(self.speed_max, 1.30)) if params.sync_mode in ("auto_fit", "keep_timing") else self.speed_max
        applied_speed = 1.0
        warning = ""
        if params.sync_mode == "keep_timing" and target_ms > 0 and raw_dur_ms > max(180, target_ms - 25):
            safe_target = max(180, target_ms - 25)
            needed = raw_dur_ms / safe_target
            applied_speed = min(effective_max_speed, max(self.speed_min, needed))
            if needed > effective_max_speed:
                warning = f"Lệch thời gian ({raw_dur_ms}ms > {target_ms}ms), đã nén an toàn {effective_max_speed:.2f}x"
        elif params.sync_mode == "auto_fit" and available_ms > 0 and raw_dur_ms > available_ms:
            needed = raw_dur_ms / available_ms
            applied_speed = min(effective_max_speed, max(1.0, needed))
            if needed > effective_max_speed:
                warning = f"Lệch thời gian ({raw_dur_ms}ms > {available_ms}ms), đã nén an toàn {effective_max_speed:.2f}x"
        elif params.sync_mode == "natural_voice" and available_ms > 0 and raw_dur_ms > available_ms + tol_ms:
            warning = f"Lệch thời gian > ±{tol_ms}ms ({raw_dur_ms}ms > {available_ms}ms)"

        out_wav = Path(output_dir) / f"dub_{segment.index:04d}_{segment.speaker_id}.wav"
        self._apply_audio_fx(
            src_path=work_src,
            dst_path=out_wav,
            speed=applied_speed,
            volume_pct=params.volume_pct,
            pitch_semitones=params.pitch_semitones,
            fade_in_ms=max(10, int(params.fade_in_ms)),
            fade_out_ms=max(15, int(params.fade_out_ms)),
        )
        final_dur_ms = self.audio_engine.get_duration_ms(out_wav)
        if (
            params.sync_mode in ("auto_fit", "keep_timing")
            and available_ms > 0
            and final_dur_ms > available_ms + 15
            and applied_speed < effective_max_speed
        ):
            extra_ratio = final_dur_ms / max(160, available_ms - 10)
            corr_speed = min(effective_max_speed, applied_speed * extra_ratio)
            if corr_speed > applied_speed + 0.01:
                applied_speed = corr_speed
                self._apply_audio_fx(
                    src_path=work_src,
                    dst_path=out_wav,
                    speed=applied_speed,
                    volume_pct=params.volume_pct,
                    pitch_semitones=params.pitch_semitones,
                    fade_in_ms=max(10, int(params.fade_in_ms)),
                    fade_out_ms=max(15, int(params.fade_out_ms)),
                )
                final_dur_ms = self.audio_engine.get_duration_ms(out_wav)
        if work_src == trimmed_tmp and trimmed_tmp.is_file():
            try:
                trimmed_tmp.unlink()
            except Exception:
                pass

        # Đánh dấu rõ câu vượt ngưỡng đồng bộ ±120ms (cấu hình được) và tách bạch khỏi lip-sync
        drift_ms = (final_dur_ms - available_ms) if (available_ms > 0 and final_dur_ms > 0) else 0
        flags = list(getattr(segment, "quality_flags", []) or [])
        flags = [f for f in flags if f != "SYNC_DRIFT"]
        if drift_ms > tol_ms:
            flags.append("SYNC_DRIFT")
            if not warning:
                warning = f"Lệch thời gian +{drift_ms}ms (vượt ngưỡng ±{tol_ms}ms)"
            segment.tts_status = "warning"
        else:
            segment.tts_status = "ok"
        segment.quality_flags = flags

        # Khóa đồng bộ Phụ đề <-> Giọng đọc trong vùng khoảng trống an toàn (không dịch chuyển cả timeline)
        if final_dur_ms > 0 and params.sync_mode != "keep_timing":
            voice_end_ms = segment.start_ms + final_dur_ms
            if voice_end_ms > segment.end_ms:
                max_safe_end = (segment.start_ms + hard_limit_ms) if hard_limit_ms is not None else voice_end_ms
                segment.end_ms = max(segment.end_ms, min(voice_end_ms, max_safe_end))

        segment.tts_audio_path = str(out_wav)
        segment.tts_duration_ms = final_dur_ms
        segment.tts_speed_applied = round(applied_speed * params.speed, 2)
        segment.duration_warning = warning
        segment.aligned_start_ms = int(segment.start_ms)
        segment.aligned_end_ms = int(segment.start_ms + final_dur_ms) if final_dur_ms > 0 else int(segment.end_ms)
        segment.start_drift_ms = 0
        segment.end_drift_ms = int(drift_ms)
        if hasattr(segment, "compute_dubbing_text_hash"):
            segment.dubbing_text_hash = segment.compute_dubbing_text_hash()
        return segment

    def synthesize_batch_resilient(
        self,
        provider_resolver: Callable[[str], Any],
        segments: list[Segment],
        voice_map: dict[str, CharacterVoiceConfig],
        default_voice: CharacterVoiceConfig,
        params: DubAudioParams,
        output_dir: Path,
        indices: list[int] | None = None,
        video_duration_ms: int = 0,
        compute_mode: str = "gpu",
        clone_consent_confirmed: bool = False,
        max_line_retries: int = 2,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_line_saved: Callable[[Segment], None] | None = None,
        shorten_dubbing_text_fn: Callable[[Segment, int, int], str | None] | None = None,
    ) -> DubBatchStats:
        """Tạo giọng hàng loạt bền bỉ: tự lưu từng dòng, dòng lỗi không hủy cả lô, có ETA & tự dự phòng Local V1."""
        selected = sorted({i for i in indices if 0 <= i < len(segments)}) if indices is not None else list(range(len(segments)))
        total = len(selected)
        t0 = time.monotonic()
        completed = 0
        failed_ids: list[int] = []

        for step_i, pos in enumerate(selected, start=1):
            if control:
                control.check_point()
            seg = segments[pos]
            next_start = segments[pos + 1].start_ms if (pos + 1) < len(segments) else None
            vcfg = voice_map.get(seg.speaker_id, default_voice)

            eta_str = ""
            if completed > 0:
                avg_s = (time.monotonic() - t0) / completed
                rem_s = int(round(avg_s * (total - step_i + 1)))
                eta_str = f" · Còn ~{rem_s}s"
            if on_progress:
                on_progress(step_i - 1, total, f"Đang tạo giọng câu #{seg.index} ({seg.speaker_id}) [{step_i}/{total}]{eta_str}")

            text_check = (getattr(seg, "dubbing_text", "") or seg.translated_text or seg.source_text or "").strip()
            if not text_check or not re.search(r"\w", text_check):
                seg.tts_audio_path = ""
                seg.tts_duration_ms = 0
                seg.duration_warning = ""
                completed += 1
                if on_line_saved:
                    on_line_saved(seg)
                continue

            last_err = ""
            ok = False
            from core.project_isolation import validate_audio_signal

            ff = self.audio_engine._resolve_ffmpeg() or "ffmpeg"
            for attempt in range(max_line_retries + 1):
                try:
                    self.synthesize_line(
                        provider_resolver=provider_resolver,
                        segment=seg,
                        voice_cfg=vcfg,
                        params=params,
                        output_dir=output_dir,
                        next_start_ms=next_start,
                        video_duration_ms=video_duration_ms,
                        compute_mode=compute_mode,
                        clone_consent_confirmed=clone_consent_confirmed,
                        shorten_dubbing_text_fn=shorten_dubbing_text_fn,
                    )
                    # Kiểm định tín hiệu âm thanh thực tế (RMS/Peak/Duration) — cấm công nhận file rỗng/im lặng
                    vchk = validate_audio_signal(seg.tts_audio_path or "", ffmpeg_path=str(ff))
                    if not vchk.valid:
                        raise RuntimeError(f"Audio TTS không hợp lệ: {vchk.reason}")
                    ok = True
                    break
                except Exception as exc:
                    last_err = str(exc)
                    if attempt < max_line_retries:
                        time.sleep(0.45 * (attempt + 1))

            # Nếu nguồn giọng trực tuyến (vd: Edge-TTS bị ngắt WebSocket 1006) vẫn lỗi sau khi thử lại -> tự dự phòng mượt sang Local V1 (Piper ONNX)
            if not ok and vcfg.provider_id not in ("local_v1", "piper"):
                try:
                    fb_cfg = CharacterVoiceConfig(
                        speaker_id=vcfg.speaker_id,
                        display_name="Ngọc Huyền (Dự phòng Local V1)",
                        provider_id="local_v1",
                        voice_id="ngochuyen1-ngoc_huyen",
                        speed=vcfg.speed,
                        pitch=vcfg.pitch,
                    )
                    self.synthesize_line(
                        provider_resolver=provider_resolver,
                        segment=seg,
                        voice_cfg=fb_cfg,
                        params=params,
                        output_dir=output_dir,
                        next_start_ms=next_start,
                        video_duration_ms=video_duration_ms,
                        compute_mode=compute_mode,
                        clone_consent_confirmed=clone_consent_confirmed,
                    )
                    vchk = validate_audio_signal(seg.tts_audio_path or "", ffmpeg_path=str(ff))
                    if vchk.valid:
                        ok = True
                except Exception as fb_exc:
                    last_err = f"{last_err} | Dự phòng Local V1: {fb_exc}"

            if ok:
                completed += 1
                if on_line_saved:
                    on_line_saved(seg)
            else:
                seg.duration_warning = f"LỖI: {last_err[:120]}"
                failed_ids.append(seg.index)
                if on_line_saved:
                    on_line_saved(seg)

        if on_progress:
            on_progress(total, total, f"Hoàn tất: {completed}/{total} câu · Lỗi: {len(failed_ids)}")
        return DubBatchStats(
            total=total,
            completed=completed,
            failed=len(failed_ids),
            failed_indices=failed_ids,
            elapsed_sec=round(time.monotonic() - t0, 2),
        )


class VocalSeparatorAndMixer:
    """Tách giọng gốc / giữ nhạc nền và phối âm đa track có Sidechain Ducking & Loudness Normalization."""

    def __init__(self, audio_engine: AudioEngine) -> None:
        self.audio_engine = audio_engine

    def separate_vocals_and_bgm(
        self,
        video_path: Path,
        out_dir: Path,
        on_progress: Callable[[int, int, str], None] | None = None,
        models_root: Path | None = None,
        options: Any = None,
        control: Any = None,
    ) -> tuple[Path, Path, str]:
        """Tách track giọng gốc (vocals) và nhạc nền/hiệu ứng (background) bằng DEMO98 AI AUDIO SEPARATOR (UVR/Demucs ONNX)."""
        ffmpeg = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("Không tìm thấy FFmpeg để tách âm thanh.")
        out_dir.mkdir(parents=True, exist_ok=True)

        # Ưu tiên tuyệt đối chạy inference AI thật bằng UVR MDX-Net / HTDemucs ONNX nếu đã cài model
        m_root = Path(models_root) if models_root else Path("models")
        try:
            from core.uvr_engine import Demo98AudioSeparator, SeparationOptions

            sep = Demo98AudioSeparator(models_root=m_root, ffmpeg_path=str(ffmpeg))
            sep_opts = options if isinstance(options, SeparationOptions) else SeparationOptions(mode="auto")
            if sep.select_best_ready_model(sep_opts.mode, sep_opts.custom_model_name) is not None:
                res = sep.separate(
                    media_path=video_path,
                    out_dir=out_dir,
                    options=sep_opts,
                    control=control,
                    on_progress=on_progress,
                )
                note = (
                    f"Đã tách âm thanh AI bằng {res.model_used} ({res.device_used} · {res.duration_sec:.1f}s).\n"
                    f"Giữ tối đa nhạc nền & hiệu ứng môi trường, thời lượng chuẩn trục video gốc."
                )
                return res.clean_vocals_wav, res.background_wav, note
        except Exception as exc:
            if on_progress:
                on_progress(15, 100, f"Không chạy được UVR ONNX ({exc}), chuyển dự phòng FFmpeg...")

        vocals_wav = out_dir / f"{video_path.stem}_vocals.wav"
        bgm_wav = out_dir / f"{video_path.stem}_bgm.wav"

        if on_progress:
            on_progress(20, 100, "Đang trích xuất và tách track giọng gốc / nhạc nền (dự phòng FFmpeg)...")

        cmd_bgm = [
            str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(video_path), "-vn",
            "-af", "stereotools=mlev=0.18:slev=1.15,lowpass=f=14000",
            "-ar", "44100", "-ac", "2", str(bgm_wav),
        ]
        cmd_voc = [
            str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
            "-i", str(video_path), "-vn",
            "-af", "pan=mono|c0=0.5*c0+0.5*c1,highpass=f=120,lowpass=f=4500",
            "-ar", "44100", "-ac", "1", str(vocals_wav),
        ]
        r1 = subprocess.run(cmd_bgm, capture_output=True, check=False, **no_window_kwargs())
        r2 = subprocess.run(cmd_voc, capture_output=True, check=False, **no_window_kwargs())
        if r1.returncode != 0 or r2.returncode != 0:
            raise RuntimeError("Không thể tách âm thanh từ video gốc.")
        note = "Đã tách giọng gốc & nhạc nền (dự phòng FFmpeg — cài model UVR ONNX để đạt chất lượng AI)."
        if on_progress:
            on_progress(100, 100, note)
        return vocals_wav, bgm_wav, note

    def mix_final_audio(
        self,
        dub_wav: Path,
        output_wav: Path,
        mix: DubMixConfig,
        video_path: Path | None = None,
        normalize: bool = True,
    ) -> Path:
        """Phối âm hoàn chỉnh: Giọng lồng tiếng AI + Giọng phim gốc / Nhạc nền + Sidechain Ducking + Chuẩn hóa."""
        ffmpeg = self.audio_engine._resolve_ffmpeg()
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        if not ffmpeg:
            shutil.copy2(dub_wav, output_wav)
            return output_wav

        ai_vol = max(0.0, mix.ai_voice_pct / 100.0)
        orig_vol = max(0.0, mix.orig_voice_pct / 100.0)
        bgm_vol = max(0.0, mix.bgm_pct / 100.0)
        duck_ratio = max(1.5, 1.0 + (mix.ducking_pct / 100.0) * 8.0)

        # Kiểm tra video gốc có thực sự chứa audio stream hay không (tránh lỗi [1:a] trên video câm)
        from core.video_merger import probe_video_clip

        video_has_audio = False
        if video_path and video_path.is_file() and mix.mode != "mute_orig" and orig_vol > 0.001:
            vp = probe_video_clip(video_path, ffmpeg_path=str(ffmpeg))
            video_has_audio = bool(vp.has_audio)

        has_video_audio = video_has_audio
        has_sep_bgm = bool(mix.mode == "ai_separate" and mix.separated_bgm_path and Path(mix.separated_bgm_path).is_file())
        has_extra_bgm = bool(mix.bgm_file and Path(mix.bgm_file).is_file() and bgm_vol > 0.001)
        use_sidechain = bool(
            has_sep_bgm or (has_video_audio and mix.mode == "duck_orig" and mix.ducking_pct > 0)
        )

        vid_dur_s = 0.0
        if video_path and video_path.is_file():
            vid_dur_ms = self.audio_engine.get_duration_ms(video_path)
            if vid_dur_ms > 0:
                vid_dur_s = vid_dur_ms / 1000.0
        pad_chain = f",apad=whole_dur={vid_dur_s:.3f}" if vid_dur_s > 0 else ""

        cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(dub_wav)]
        if use_sidechain:
            fc: list[str] = [
                f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={ai_vol:.2f}{pad_chain},asplit=2[ai_mix][ai_sc]"
            ]
        else:
            fc = [
                f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={ai_vol:.2f}{pad_chain}[ai_mix]"
            ]
        mix_inputs = ["[ai_mix]"]
        inp_idx = 1

        if has_sep_bgm:
            cmd.extend(["-i", str(mix.separated_bgm_path)])
            fc.append(f"[{inp_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={bgm_vol:.2f}[bgm_raw]")
            fc.append(f"[bgm_raw][ai_sc]sidechaincompress=threshold=0.02:ratio={duck_ratio:.1f}:attack=30:release=250[bgm_duck]")
            mix_inputs.append("[bgm_duck]")
            inp_idx += 1
        elif has_video_audio and video_path is not None:
            cmd.extend(["-i", str(video_path)])
            if use_sidechain:
                fc.append(f"[{inp_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={orig_vol:.2f}[orig_raw]")
                fc.append(f"[orig_raw][ai_sc]sidechaincompress=threshold=0.02:ratio={duck_ratio:.1f}:attack=30:release=250[orig_duck]")
                mix_inputs.append("[orig_duck]")
            else:
                fc.append(f"[{inp_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={orig_vol:.2f}[orig_keep]")
                mix_inputs.append("[orig_keep]")
            inp_idx += 1

        if has_extra_bgm:
            cmd.extend(["-stream_loop", "-1", "-i", str(mix.bgm_file)])
            fc.append(f"[{inp_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={bgm_vol:.2f}[ebgm]")
            mix_inputs.append("[ebgm]")
            inp_idx += 1

        if len(mix_inputs) > 1:
            fc.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=first:normalize=0[mixed]")
        else:
            fc.append("[ai_mix]acopy[mixed]")

        trim_chain = f",apad=whole_dur={vid_dur_s:.3f},atrim=0:{vid_dur_s:.3f},asetpts=PTS-STARTPTS" if vid_dur_s > 0 else ""
        if normalize:
            fc.append(f"[mixed]alimiter=limit=0.95:attack=5:release=50{trim_chain}[aout]")
        else:
            fc.append(f"[mixed]acopy{trim_chain}[aout]")

        cmd.extend(["-filter_complex", ";".join(fc), "-map", "[aout]", "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(output_wav)])
        res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
        if res.returncode == 0 and output_wav.exists():
            return output_wav
        shutil.copy2(dub_wav, output_wav)
        return output_wav


class DubExporter:
    """Xuất 8 định dạng Video & Âm thanh lồng tiếng bằng FFmpeg (không bao giờ ghi đè video gốc)."""

    _RES_MAP = {
        "720p": "scale=-2:720",
        "1080p": "scale=-2:1080",
        "2k": "scale=-2:1440",
        "4k": "scale=-2:2160",
    }

    def __init__(self, audio_engine: AudioEngine) -> None:
        self.audio_engine = audio_engine

    def export(
        self,
        mixed_wav: Path,
        output_path: Path,
        options: DubExportOptions,
        video_path: Path | None = None,
        segments: list[Segment] | None = None,
    ) -> Path:
        out = Path(output_path)
        if video_path and out.resolve() == Path(video_path).resolve():
            raise ValueError("Không được phép ghi đè lên tệp video gốc!")
        out.parent.mkdir(parents=True, exist_ok=True)

        fmt = options.export_format
        if fmt == "srt":
            doc = SubtitleDocument(format="srt", source_path="", segments=segments or [])
            export_subtitle(doc, out, use_translated=True)
            return out

        if fmt == "lines_folder":
            out.mkdir(parents=True, exist_ok=True)
            for s in segments or []:
                if s.tts_audio_path and Path(s.tts_audio_path).is_file():
                    shutil.copy2(s.tts_audio_path, out / Path(s.tts_audio_path).name)
            return out

        ffmpeg = self.audio_engine._resolve_ffmpeg()
        if not ffmpeg:
            raise RuntimeError("Không tìm thấy FFmpeg để xuất file.")

        if fmt == "wav":
            shutil.copy2(mixed_wav, out)
            return out

        if fmt == "mp3":
            cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(mixed_wav), "-c:a", "libmp3lame", "-b:a", "320k", str(out)]
        elif fmt == "aac":
            cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(mixed_wav), "-c:a", "aac", "-b:a", "192k", str(out)]
        elif fmt == "mkv_multi":
            if not video_path or not video_path.is_file():
                raise FileNotFoundError("Cần nạp video gốc để xuất MKV nhiều track âm thanh.")
            cmd = [
                str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error",
                "-i", str(video_path), "-i", str(mixed_wav),
                "-map", "0:v:0", "-map", "1:a:0", "-map", "0:a?",
                "-metadata:s:a:0", "language=vie", "-metadata:s:a:0", "title=Lồng tiếng AI (Việt)",
                "-metadata:s:a:1", "title=Âm thanh gốc",
                "-c:v", "copy", "-c:a:0", "aac", "-b:a:0", "192k", "-c:a:1", "copy",
                "-shortest", str(out),
            ]
        else:
            # mp4 hoặc mp4_with_sub — hỗ trợ đầy đủ HardSub libass chuẩn Unicode, SoftSub, Sidecar SRT/ASS
            if not video_path or not video_path.is_file():
                raise FileNotFoundError("Cần nạp video gốc để xuất Video MP4 lồng tiếng.")

            from core.hardsub_ass import (
                HardSubStyle,
                escape_ffmpeg_ass_filter_path,
                generate_ass_file,
            )
            from core.project_isolation import validate_audio_signal
            from core.video_merger import detect_hardware_h264_encoder, probe_video_clip

            # Kiểm định âm thanh đầu vào trước khi ghép vào video
            aud_chk = validate_audio_signal(mixed_wav, ffmpeg_path=str(ffmpeg))
            if not aud_chk.valid:
                raise RuntimeError(f"Âm thanh lồng tiếng đầu vào không hợp lệ: {aud_chk.reason}")

            v_info = probe_video_clip(video_path, ffmpeg_path=str(ffmpeg))
            vw = v_info.width if v_info.width > 0 else 1920
            vh = v_info.height if v_info.height > 0 else 1080

            # Xuất sidecar SRT / ASS nếu người dùng chọn
            if options.export_srt_sidecar and segments:
                srt_side = out.with_suffix(".srt")
                export_subtitle(SubtitleDocument(format="srt", source_path=str(srt_side), segments=segments), srt_side, use_translated=True)

            want_hardsub = (
                (fmt == "mp4_with_sub" or options.hardsub_enabled)
                and options.subtitle_mode != "none"
                and bool(segments or options.subtitle_ass_path or options.subtitle_srt_path)
            )

            ass_file: Path | None = None
            if (want_hardsub or options.export_ass_sidecar) and segments:
                ass_target = out.with_suffix(".ass") if options.export_ass_sidecar else out.parent / f".{out.stem}_burn.ass"
                st = options.hardsub_style if isinstance(options.hardsub_style, HardSubStyle) else HardSubStyle()
                ass_file = generate_ass_file(
                    segments=segments,
                    out_ass=ass_target,
                    video_width=vw,
                    video_height=vh,
                    style=st,
                    mode=options.subtitle_mode if options.subtitle_mode in ("vi", "orig", "bilingual") else "vi",
                )
            elif options.subtitle_ass_path and Path(options.subtitle_ass_path).is_file():
                ass_file = Path(options.subtitle_ass_path)

            # Bước tiền xử lý Che / Xóa phụ đề gốc AI (RapidOCR + MI-GAN / LaMa / VSR STTN CUDA) trước khi ghi phụ đề Việt
            active_masks = [r for r in (options.sub_masks or []) if getattr(r, "enabled", True) and getattr(r, "visible", True)]
            erased_tmp_video: Path | None = None
            src_video_for_mux = Path(video_path)
            if active_masks:
                from core.sub_mask import SubMaskEngine, export_video_with_sub_masks
                from core.text_engine.exporter import TextExportOptions

                erased_tmp_video = out.parent / f".{out.stem}_sub_erased.mp4"
                mask_opts = TextExportOptions(
                    resolution=options.resolution if options.resolution in {"720p", "1080p", "2k", "4k"} else "source",
                    fps=0 if options.keep_fps else 30,
                    aspect_ratio="source",
                    prefer_gpu=bool(options.prefer_gpu),
                )
                export_video_with_sub_masks(
                    video_path=Path(video_path),
                    regions=active_masks,
                    output_mp4=erased_tmp_video,
                    options=mask_opts,
                    audio_engine=self.audio_engine,
                    mask_engine=SubMaskEngine(prefer_gpu=bool(options.prefer_gpu)),
                )
                if erased_tmp_video.is_file() and erased_tmp_video.stat().st_size > 1024:
                    src_video_for_mux = erased_tmp_video

            # Nếu có các lớp Text / Phụ đề S1 / S2 đã chỉnh kiểu trực tiếp -> dùng TextRenderer RGBA hợp nhất
            # để Preview và Render khớp 100% font, kích thước, màu sắc, viền, bóng, glow, neon, gradient, 3D, animation!
            custom_text_layers = [ly for ly in (options.text_layers or []) if getattr(ly, "visible", True)]
            if custom_text_layers:
                from core.text_engine.exporter import TextExportOptions, export_video_with_text_layers

                res_key = options.resolution if options.resolution in {"720p", "1080p", "2K", "2k", "1440p", "4K", "4k", "2160p"} else (
                    "720p" if min(vw, vh) <= 720 else ("4K" if min(vw, vh) >= 2160 else ("2K" if min(vw, vh) >= 1440 else "1080p"))
                )
                txt_opts = TextExportOptions(
                    resolution=res_key,
                    fps=int(round(v_info.fps)) if (options.keep_fps and v_info.fps in (24, 25, 30, 50, 60)) else 30,
                    aspect_ratio="source",
                    audio_path=Path(mixed_wav),
                    prefer_gpu=bool(options.prefer_gpu),
                )
                export_video_with_text_layers(
                    video_path=src_video_for_mux,
                    layers=custom_text_layers,
                    output_mp4=out,
                    options=txt_opts,
                    audio_engine=self.audio_engine,
                    renderer=options.text_renderer,
                )
                if erased_tmp_video is not None:
                    try:
                        erased_tmp_video.unlink(missing_ok=True)
                    except Exception:
                        pass
                return out

            cmd = [str(ffmpeg), "-y", "-hide_banner", "-loglevel", "error", "-i", str(src_video_for_mux), "-i", str(mixed_wav)]
            soft_sub_srt: Path | None = None
            if options.embed_softsub and segments:
                soft_sub_srt = out.parent / f".{out.stem}_soft.srt"
                export_subtitle(SubtitleDocument(format="srt", source_path=str(soft_sub_srt), segments=segments), soft_sub_srt, use_translated=True)
                cmd.extend(["-i", str(soft_sub_srt)])

            vf_parts: list[str] = []
            if options.resolution in self._RES_MAP and erased_tmp_video is None:
                vf_parts.append(self._RES_MAP[options.resolution])
            if want_hardsub:
                if ass_file and ass_file.is_file():
                    esc = escape_ffmpeg_ass_filter_path(ass_file)
                    vf_parts.append(f"ass='{esc}'")
                elif options.subtitle_srt_path and Path(options.subtitle_srt_path).is_file():
                    esc = escape_ffmpeg_ass_filter_path(Path(options.subtitle_srt_path))
                    vf_parts.append(f"subtitles='{esc}'")

            cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])
            if soft_sub_srt is not None:
                cmd.extend(["-map", "2:s:0", "-c:s", "mov_text", "-metadata:s:s:0", "language=vie"])

            if vf_parts:
                # KHÔNG dùng Stream Copy khi Burn-in phụ đề hoặc resize
                enc, _ = detect_hardware_h264_encoder(str(ffmpeg))
                if enc == "h264_nvenc":
                    v_enc = ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20", "-pix_fmt", "yuv420p"]
                elif enc == "h264_qsv":
                    v_enc = ["-c:v", "h264_qsv", "-preset", "medium", "-global_quality", "20", "-pix_fmt", "yuv420p"]
                elif enc == "h264_amf":
                    v_enc = ["-c:v", "h264_amf", "-quality", "balanced", "-pix_fmt", "yuv420p"]
                else:
                    v_enc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p"]
                cmd.extend(["-vf", ",".join(vf_parts), *v_enc])
            else:
                cmd.extend(["-c:v", "copy"])

            # Đồng bộ độ dài audio theo đúng video gốc bằng apad + không dùng -shortest tùy tiện cắt video
            v_dur = v_info.duration_sec if v_info.duration_sec > 0 else 0.0
            if v_dur > 0:
                cmd.extend(["-af", f"apad,atrim=0:{v_dur:.6f}"])
            cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)])

            try:
                res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, **no_window_kwargs())
            finally:
                if erased_tmp_video is not None and erased_tmp_video.is_file():
                    try:
                        erased_tmp_video.unlink()
                    except OSError:
                        pass
            if res.returncode != 0 or not out.exists():
                raise RuntimeError(f"Xuất {fmt} thất bại: {res.stderr.strip()[:350]}")
            return out

        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, **no_window_kwargs())
        if res.returncode != 0 or not out.exists():
            raise RuntimeError(f"Xuất {fmt} thất bại: {res.stderr.strip()[:350]}")
        return out
