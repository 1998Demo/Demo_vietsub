from __future__ import annotations

import gc
import importlib.util
import json
import math
import subprocess
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from core.project_isolation import validate_audio_signal
from core.subprocess_utils import no_window_kwargs
from core.task_queue import TaskCancelledError, TaskControl

# 12 nhóm cấu hình UVR JSON chuẩn
UVR_CATALOG_GROUPS: tuple[str, ...] = (
    "vr_download_list",
    "mdx_download_list",
    "demucs_download_list",
    "mdx_download_vip_list",
    "mdx23_download_list",
    "mdx23c_download_list",
    "roformer_download_list",
    "other_network_list",
    "other_network_list_new",
    "mdx23c_download_vip_list",
    "vr_download_vip_list",
    "demucs_download_vip_list",
)

UVR_VIP_GROUPS: set[str] = {
    "mdx_download_vip_list",
    "mdx23c_download_vip_list",
    "vr_download_vip_list",
    "demucs_download_vip_list",
}

UVR_MODES: list[tuple[str, str]] = [
    ("auto", "1. Tự động AI (Phân tích mẫu âm thanh)"),
    ("ultra_fast", "2. Siêu nhanh (MDX-Net · Máy yếu)"),
    ("balanced", "3. Cân bằng (Tách giọng & lọc nhiễu)"),
    ("high_quality", "4. Chất lượng cao (MDX23C / RoFormer / Demucs)"),
    ("tv_drama", "5. Chuyên phim truyền hình (Ưu tiên thoại & SFX)"),
    ("short_video", "6. Chuyên video ngắn (TikTok / Shorts / Reels)"),
    ("heavy_noise", "7. Âm thanh nhiễu nặng (DeNoise + DeReverb)"),
    ("custom", "8. Tùy chỉnh chuyên sâu"),
]

DEVICE_MODES: list[tuple[str, str]] = [
    ("auto_device", "Tự động (Auto Device)"),
    ("cpu_only", "Chỉ dùng CPU (CPU Only)"),
    ("gpu_accel", "Tăng tốc GPU (CUDA / DirectML)"),
    ("low_memory", "Tiết kiệm RAM/VRAM (Low Memory)"),
    ("high_perf", "Hiệu năng tối đa (High Performance)"),
]


@dataclass
class AudioSampleAnalysis:
    """Kết quả phân tích đoạn âm thanh mẫu cho chế độ Tự động AI."""

    rms_db: float
    noise_floor_db: float
    silence_ratio: float
    speech_presence: bool
    is_noisy: bool
    recommended_mode: str
    recommend_denoise: bool
    summary: str


def analyze_audio_sample(audio: np.ndarray, sr: int = 44100) -> AudioSampleAnalysis:
    """Phân tích đoạn âm thanh mẫu (mức nhiễu, tỷ lệ im lặng, sự hiện diện lời thoại) bằng numpy thật."""
    mono = np.mean(audio, axis=0) if audio.ndim == 2 else audio
    n = len(mono)
    if n < 1024:
        return AudioSampleAnalysis(-120.0, -120.0, 1.0, False, False, "ultra_fast", False, "Đoạn âm thanh quá ngắn.")

    # Chia khung 50ms để đo phân bố năng lượng
    win = max(256, int(sr * 0.05))
    n_frames = n // win
    frames = mono[: n_frames * win].reshape(n_frames, win)
    rms_frames = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
    db_frames = 20.0 * np.log10(rms_frames)

    rms_all = float(np.sqrt(np.mean(mono * mono) + 1e-12))
    rms_db = 20.0 * math.log10(rms_all)
    noise_floor_db = float(np.percentile(db_frames, 15))
    silence_ratio = float(np.mean(db_frames < -48.0))
    speech_presence = bool(rms_db > -45.0 and silence_ratio < 0.92)
    is_noisy = bool(noise_floor_db > -38.0 and speech_presence)

    if not speech_presence:
        rec_mode = "ultra_fast"
        summary = f"Ít hoặc không có lời thoại (RMS={rms_db:.1f} dB, im lặng {silence_ratio*100:.0f}%)."
    elif is_noisy:
        rec_mode = "heavy_noise"
        summary = f"Phát hiện nhiễu nền đáng kể (Noise floor={noise_floor_db:.1f} dB) → đề xuất bật lọc nhiễu AI."
    else:
        rec_mode = "balanced"
        summary = f"Âm thanh sạch ổn định (RMS={rms_db:.1f} dB, Noise floor={noise_floor_db:.1f} dB) → chế độ Cân bằng."

    return AudioSampleAnalysis(
        rms_db=round(rms_db, 1),
        noise_floor_db=round(noise_floor_db, 1),
        silence_ratio=round(silence_ratio, 3),
        speech_presence=speech_presence,
        is_noisy=is_noisy,
        recommended_mode=rec_mode,
        recommend_denoise=is_noisy,
        summary=summary,
    )


@dataclass
class UVRModelEntry:
    """Một model trong danh mục DEMO98 AI AUDIO SEPARATOR."""

    name: str
    group: str
    arch: str
    function: str
    size_mb: float = 0.0
    sample_rate: int = 44100
    primary_stem: str = "Vocals"
    backend: str = "onnxruntime"  # onnxruntime | audio_separator
    local_rel: str = ""
    config_rel: str = ""
    url: str = ""
    is_vip: bool = False
    n_fft: int = 6144
    dim_f: int = 3072
    dim_t: int = 256
    hop_length: int = 1024
    compensate: float = 1.035
    chunk_samples: int = 343980
    stems: list[str] = field(default_factory=list)


@dataclass
class UVRModelStatus:
    """Trạng thái thực tế của model sau khi kiểm tra file & khả năng khởi tạo inference."""

    entry: UVRModelEntry
    status: str  # ready | installed | not_installed | missing_config | incompatible | vip_locked | failed
    status_label: str
    device_support: str
    local_path: Path | None = None
    note: str = ""


@dataclass
class SeparationOptions:
    """Cấu hình xử lý âm thanh AI từ người dùng."""

    mode: str = "auto"  # auto | ultra_fast | balanced | high_quality | pro | custom
    custom_model_name: str = ""
    auto_separate_vocals: bool = True
    keep_bgm: bool = True
    prioritize_sfx: bool = True
    denoise_ai: bool = True
    denoise_strength: int = 50  # 0..100% (áp dụng trực tiếp vào afftdn nr/nf)
    dereverb_ai: bool = False
    dereverb_strength: int = 0  # 0..100%
    normalize_lufs: bool = True
    target_lufs: float = -16.0
    anti_clipping: bool = True
    auto_device: bool = True
    device_mode: str = "auto_device"  # auto_device | cpu_only | gpu_accel | low_memory | high_perf
    export_stems: bool = False
    preview_duration_sec: float = 0.0  # 0 = toàn bộ video; 5/10/15/30 = nghe thử đoạn mẫu


@dataclass
class SeparationResult:
    """Kết quả tách âm thanh AI thực tế — KHÔNG tạo track giả."""

    original_audio: Path
    vocals_wav: Path
    background_wav: Path
    clean_vocals_wav: Path
    model_used: str
    backend_used: str
    device_used: str
    sample_rate: int
    duration_sec: float
    has_independent_stems: bool = False
    music_wav: Path | None = None
    effects_wav: Path | None = None


def _is_safe_model_url(url: str) -> bool:
    u = (url or "").strip().lower()
    if not u:
        return False
    # Cấm tuyệt đối file thực thi .exe / .dmg / .bat / .msi / rollback URL
    forbidden_ext = (".exe", ".dmg", ".msi", ".bat", ".cmd", ".ps1", ".sh")
    if any(u.endswith(ext) for ext in forbidden_ext):
        return False
    if "rollback" in u:
        return False
    return u.startswith("https://")


def _has_onnxruntime() -> bool:
    return importlib.util.find_spec("onnxruntime") is not None


def _has_audio_separator() -> bool:
    return importlib.util.find_spec("audio_separator") is not None


def get_onnx_providers(auto_device: bool = True) -> tuple[list[str], str]:
    if not _has_onnxruntime():
        return [], "Không có ONNX Runtime"
    import onnxruntime as ort

    avail = list(ort.get_available_providers())
    if auto_device:
        if "CUDAExecutionProvider" in avail:
            return ["CUDAExecutionProvider", "CPUExecutionProvider"], "GPU CUDA + CPU"
        if "DmlExecutionProvider" in avail:
            return ["DmlExecutionProvider", "CPUExecutionProvider"], "GPU DirectML + CPU"
    return ["CPUExecutionProvider"], "CPU"


class UVRModelCatalog:
    """Quản lý danh mục model UVR đọc từ file JSON (hỗ trợ đủ 12 nhóm & import JSON người dùng)."""

    def __init__(self, models_root: Path, catalog_json: Path | None = None) -> None:
        self.models_root = Path(models_root)
        self.catalog_json = Path(catalog_json or Path("config/uvr_models_catalog.json"))
        self.entries: list[UVRModelEntry] = []
        self.reload()

    def reload(self, custom_json_path: Path | None = None) -> None:
        self.entries = []
        src = Path(custom_json_path) if custom_json_path else self.catalog_json
        if not src.is_file():
            return
        raw: dict[str, Any] = json.loads(src.read_text(encoding="utf-8"))
        for grp in UVR_CATALOG_GROUPS:
            block = raw.get(grp)
            if not block:
                continue
            is_vip = grp in UVR_VIP_GROUPS
            if isinstance(block, list):
                for item in block:
                    if not isinstance(item, dict):
                        continue
                    url = str(item.get("url") or "")
                    if url and not _is_safe_model_url(url):
                        url = ""
                    self.entries.append(
                        UVRModelEntry(
                            name=str(item.get("name", "unknown")),
                            group=grp,
                            arch=str(item.get("arch", self._infer_arch(grp))),
                            function=str(item.get("function", "Tách âm thanh AI")),
                            size_mb=float(item.get("size_mb", 0.0) or 0.0),
                            sample_rate=int(item.get("sample_rate", 44100) or 44100),
                            primary_stem=str(item.get("primary_stem", "Vocals")),
                            backend=str(item.get("backend", "onnxruntime" if str(item.get("name", "")).endswith(".onnx") else "audio_separator")),
                            local_rel=str(item.get("local_rel", "")),
                            config_rel=str(item.get("config_rel", "")),
                            url=url,
                            is_vip=is_vip,
                            n_fft=int(item.get("n_fft", 6144) or 6144),
                            dim_f=int(item.get("dim_f", 3072) or 3072),
                            dim_t=int(item.get("dim_t", 256) or 256),
                            hop_length=int(item.get("hop_length", 1024) or 1024),
                            compensate=float(item.get("compensate", 1.035) or 1.035),
                            chunk_samples=int(item.get("chunk_samples", 343980) or 343980),
                            stems=list(item.get("stems") or []),
                        )
                    )
            elif isinstance(block, dict):
                # Hỗ trợ trực tiếp định dạng JSON gốc của Ultimate Vocal Remover GUI (dict: "Display Name": "file.onnx" hoặc dict config)
                for disp_name, val in block.items():
                    fname = val if isinstance(val, str) else str(disp_name)
                    if any(fname.lower().endswith(ext) for ext in (".exe", ".dmg", ".msi")):
                        continue
                    is_onnx = fname.lower().endswith(".onnx")
                    self.entries.append(
                        UVRModelEntry(
                            name=str(disp_name),
                            group=grp,
                            arch=self._infer_arch(grp),
                            function=f"Model UVR ({self._infer_arch(grp)})",
                            backend="onnxruntime" if is_onnx else "audio_separator",
                            local_rel=f"audio_sep/{grp}/{fname}",
                            is_vip=is_vip,
                        )
                    )

    @staticmethod
    def _infer_arch(group: str) -> str:
        g = group.lower()
        if "roformer" in g:
            return "RoFormer"
        if "mdx23c" in g:
            return "MDX23C"
        if "mdx" in g:
            return "MDX-Net"
        if "demucs" in g:
            return "Demucs v4"
        if "vr_" in g:
            return "VR Architecture"
        return "Other"

    def resolve_local_path(self, entry: UVRModelEntry) -> Path | None:
        if entry.local_rel:
            p = self.models_root / entry.local_rel
            if p.is_file() and p.stat().st_size > 1024:
                return p
        # Tìm đệ quy theo tên file trong models_root/audio_sep
        sep_dir = self.models_root / "audio_sep"
        if sep_dir.exists():
            for cand in sep_dir.rglob(entry.name):
                if cand.is_file() and cand.stat().st_size > 1024:
                    return cand
        return None

    def inspect_model(self, entry: UVRModelEntry, verify_init: bool = False) -> UVRModelStatus:
        if entry.is_vip:
            return UVRModelStatus(entry, "vip_locked", "VIP (Cần quyền)", "—", None, "Không tự tải model VIP khi chưa có quyền.")
        local_p = self.resolve_local_path(entry)
        _, dev_str = get_onnx_providers(True)

        if entry.backend == "audio_separator" and not _has_audio_separator():
            st_code = "installed" if local_p else "incompatible"
            st_lbl = "Không tương thích (thiếu audio-separator/PyTorch)"
            return UVRModelStatus(entry, st_code, st_lbl, "Cần PyTorch + audio-separator", local_p, "Cài đặt `audio-separator` và `torch` để chạy kiến trúc này.")

        if local_p is None:
            return UVRModelStatus(entry, "not_installed", "Chưa cài đặt", dev_str if entry.backend == "onnxruntime" else "GPU/CPU", None)

        if entry.config_rel:
            cfg_p = self.models_root / entry.config_rel
            if not cfg_p.is_file():
                return UVRModelStatus(entry, "missing_config", "Thiếu cấu hình YAML", dev_str, local_p)

        if verify_init and entry.backend == "onnxruntime":
            try:
                import onnxruntime as ort

                sess = ort.InferenceSession(str(local_p), providers=["CPUExecutionProvider"])
                _ = sess.get_inputs()
                del sess
                gc.collect()
                return UVRModelStatus(entry, "ready", "Sẵn sàng", dev_str, local_p, "Đã xác minh khởi tạo inference thành công.")
            except Exception as exc:
                return UVRModelStatus(entry, "failed", "Lỗi khởi tạo", dev_str, local_p, str(exc)[:160])

        return UVRModelStatus(entry, "ready", "Sẵn sàng", dev_str, local_p)

    def list_statuses(self, verify_init: bool = False) -> list[UVRModelStatus]:
        return [self.inspect_model(e, verify_init=verify_init) for e in self.entries]


# ======================================================================
# Đọc / Ghi WAV Stereo float32 chuẩn 44.1kHz không phụ thuộc soundfile/scipy
# ======================================================================
def extract_wav_stereo_44k(
    media_path: Path,
    out_wav: Path,
    ffmpeg_path: str = "ffmpeg",
    duration_limit_sec: float = 0.0,
) -> tuple[np.ndarray, int]:
    """Trích xuất âm thanh stereo 44.1kHz PCM 16-bit bằng FFmpeg và trả về mảng float32 shape (2, N)."""
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error", "-i", str(media_path), "-vn"]
    if duration_limit_sec > 0:
        cmd.extend(["-t", f"{duration_limit_sec:.2f}"])
    cmd.extend(["-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out_wav)])
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **no_window_kwargs())
    if res.returncode != 0 or not out_wav.is_file():
        raise RuntimeError(f"Không thể trích xuất âm thanh từ video: {res.stderr.strip()[:250]}")
    return read_wav_float32(out_wav)


def read_wav_float32(wav_path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate()
        ch = wf.getnchannels()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if ch == 1:
        stereo = np.stack([data, data], axis=0)
    else:
        stereo = data.reshape(-1, ch)[:, :2].T.copy()
    return stereo, sr


def write_wav_float32(wav_path: Path, audio: np.ndarray, sr: int = 44100) -> Path:
    """Ghi mảng float32 shape (2, N) ra file WAV PCM 16-bit chuẩn stereo."""
    wav_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(audio, -1.0, 1.0)
    pcm = (clipped.T * 32767.0).astype(np.int16)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return wav_path


# ======================================================================
# 1. MDX-Net ONNX Inference thực tế (pure numpy STFT/ISTFT + onnxruntime)
# ======================================================================
def _stft_mdx(wave_stereo: np.ndarray, n_fft: int, hop: int, dim_f: int, dim_t: int) -> np.ndarray:
    """Biến đổi sóng stereo (2, L) sang tensor MDX-Net (1, 4, dim_f, dim_t) bằng numpy.fft.rfft."""
    win = np.hanning(n_fft).astype(np.float32)
    pad = n_fft // 2
    out = np.zeros((1, 4, dim_f, dim_t), dtype=np.float32)
    for ch in range(2):
        sig = np.pad(wave_stereo[ch], (pad, pad), mode="reflect")
        for t in range(dim_t):
            start = t * hop
            end = start + n_fft
            if end > len(sig):
                frame = np.zeros(n_fft, dtype=np.float32)
                avail = max(0, len(sig) - start)
                if avail > 0:
                    frame[:avail] = sig[start : start + avail]
            else:
                frame = sig[start:end]
            spec = np.fft.rfft(frame * win)
            out[0, ch * 2, :, t] = spec[:dim_f].real
            out[0, ch * 2 + 1, :, t] = spec[:dim_f].imag
    return out


def _istft_mdx(spec_tensor: np.ndarray, n_fft: int, hop: int, target_len: int) -> np.ndarray:
    """Biến đổi ngược tensor (1, 4, dim_f, dim_t) về sóng stereo (2, target_len) chính xác từng mẫu."""
    dim_f = spec_tensor.shape[2]
    dim_t = spec_tensor.shape[3]
    n_bins = n_fft // 2 + 1
    win = np.hanning(n_fft).astype(np.float32)
    win_sq = win * win
    pad = n_fft // 2
    buf_len = (dim_t - 1) * hop + n_fft
    result = np.zeros((2, target_len), dtype=np.float32)

    for ch in range(2):
        acc = np.zeros(buf_len, dtype=np.float32)
        norm = np.zeros(buf_len, dtype=np.float32)
        full_spec = np.zeros((n_bins, dim_t), dtype=np.complex64)
        full_spec[:dim_f, :] = spec_tensor[0, ch * 2, :, :] + 1j * spec_tensor[0, ch * 2 + 1, :, :]
        for t in range(dim_t):
            frame = np.fft.irfft(full_spec[:, t], n=n_fft).astype(np.float32)
            s = t * hop
            acc[s : s + n_fft] += frame * win
            norm[s : s + n_fft] += win_sq
        valid = norm > 1e-8
        acc[valid] /= norm[valid]
        trimmed = acc[pad : pad + target_len]
        if len(trimmed) < target_len:
            trimmed = np.pad(trimmed, (0, target_len - len(trimmed)))
        result[ch] = trimmed
    return result


def separate_with_mdx_onnx(
    audio: np.ndarray,
    model_path: Path,
    entry: UVRModelEntry,
    providers: list[str],
    control: TaskControl | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Chạy inference thật trên model MDX-Net ONNX (Kim_Vocal_2 / Inst_HQ_3 / Inst_HQ_5) theo từng chunk có overlap."""
    import onnxruntime as ort

    sess = ort.InferenceSession(str(model_path), providers=providers)
    try:
        in_name = sess.get_inputs()[0].name
        n_fft = entry.n_fft
        hop = entry.hop_length
        dim_f = entry.dim_f
        dim_t = entry.dim_t
        chunk_size = hop * (dim_t - 1)
        trim = n_fft // 2
        gen_size = max(hop, chunk_size - 2 * trim)

        total_samples = audio.shape[1]
        n_chunks = max(1, math.ceil(total_samples / gen_size))
        primary_out = np.zeros_like(audio, dtype=np.float32)

        for ci in range(n_chunks):
            if control is not None:
                control.check_point()
            if on_progress:
                on_progress(ci, n_chunks, f"Đang tách âm bằng {entry.name} (đoạn {ci + 1}/{n_chunks})...")

            out_start = ci * gen_size
            out_end = min(total_samples, out_start + gen_size)
            in_start = out_start - trim
            in_end = in_start + chunk_size

            chunk = np.zeros((2, chunk_size), dtype=np.float32)
            src_l = max(0, in_start)
            src_r = min(total_samples, in_end)
            dst_l = src_l - in_start
            dst_r = dst_l + (src_r - src_l)
            if src_r > src_l:
                chunk[:, dst_l:dst_r] = audio[:, src_l:src_r]

            spec_in = _stft_mdx(chunk, n_fft=n_fft, hop=hop, dim_f=dim_f, dim_t=dim_t)
            spec_out = sess.run(None, {in_name: spec_in})[0]
            wave_out = _istft_mdx(spec_out, n_fft=n_fft, hop=hop, target_len=chunk_size) * entry.compensate

            valid_len = out_end - out_start
            primary_out[:, out_start:out_end] = wave_out[:, trim : trim + valid_len]

        if on_progress:
            on_progress(n_chunks, n_chunks, f"Hoàn tất tách âm bằng {entry.name}.")

        secondary_out = audio - primary_out
        if entry.primary_stem.lower() == "vocals":
            return primary_out, secondary_out
        return secondary_out, primary_out
    finally:
        del sess
        gc.collect()


# ======================================================================
# 2. HTDemucs v4 ONNX Inference thực tế (4 stems: drums, bass, other, vocals)
# ======================================================================
def separate_with_htdemucs_onnx(
    audio: np.ndarray,
    model_path: Path,
    entry: UVRModelEntry,
    providers: list[str],
    control: TaskControl | None = None,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Chạy inference thật trên htdemucs.onnx (overlap-add 4 stems: vocals, background, music, effects)."""
    import onnxruntime as ort

    sess = ort.InferenceSession(str(model_path), providers=providers)
    try:
        in_name = sess.get_inputs()[0].name
        chunk_len = entry.chunk_samples  # 343980 (~7.8s @ 44.1kHz)
        overlap = int(chunk_len * 0.2)
        step = chunk_len - overlap
        total_samples = audio.shape[1]

        # Cửa sổ tam giác mượt cho overlap-add không lộ vết nối
        win = np.ones(chunk_len, dtype=np.float32)
        ramp = np.linspace(0.0, 1.0, overlap, dtype=np.float32)
        win[:overlap] = ramp
        win[-overlap:] = ramp[::-1]

        stems_acc = np.zeros((4, 2, total_samples), dtype=np.float32)
        weight_acc = np.zeros(total_samples, dtype=np.float32)

        starts = list(range(0, max(1, total_samples), step))
        n_chunks = len(starts)
        for ci, s0 in enumerate(starts):
            if control is not None:
                control.check_point()
            if on_progress:
                on_progress(ci, n_chunks, f"Đang tách 4 track bằng HTDemucs v4 (đoạn {ci + 1}/{n_chunks})...")

            s1 = min(total_samples, s0 + chunk_len)
            seg_len = s1 - s0
            buf = np.zeros((1, 2, chunk_len), dtype=np.float32)
            buf[0, :, :seg_len] = audio[:, s0:s1]

            # Output shape: [1, 4, 2, chunk_len] -> [drums, bass, other, vocals]
            out_stems = sess.run(None, {in_name: buf})[0][0]
            w = win[:seg_len]
            if ci == 0:
                w = w.copy()
                w[: min(overlap, seg_len)] = 1.0
            if s1 >= total_samples:
                w = w.copy()
                w[max(0, seg_len - overlap) :] = 1.0

            stems_acc[:, :, s0:s1] += out_stems[:, :, :seg_len] * w[None, None, :]
            weight_acc[s0:s1] += w

        if on_progress:
            on_progress(n_chunks, n_chunks, "Hoàn tất tách 4 track HTDemucs v4.")

        weight_acc = np.maximum(weight_acc, 1e-6)
        stems_acc /= weight_acc[None, None, :]

        drums = stems_acc[0]
        bass = stems_acc[1]
        other = stems_acc[2]
        vocals = stems_acc[3]
        background = drums + bass + other
        music = drums + bass
        effects = other
        return vocals, background, music, effects
    finally:
        del sess
        gc.collect()


def postprocess_clean_vocals(
    vocals_wav: Path,
    out_clean_wav: Path,
    denoise: bool = True,
    dereverb: bool = False,
    denoise_strength: int = 50,
    dereverb_strength: int = 0,
    ffmpeg_path: str = "ffmpeg",
) -> Path:
    """Làm sạch giọng tách theo đúng cường độ thực tế (0..100%), giữ nguyên thời lượng gốc."""
    filters: list[str] = []
    dn_s = max(0, min(100, int(denoise_strength)))
    dr_s = max(0, min(100, int(dereverb_strength)))

    if denoise and dn_s > 0:
        # Quy đổi 1..100% sang mức giảm nhiễu thực tế 4..24 dB & ngưỡng -36..-20 dB
        nr_db = 4.0 + (dn_s / 100.0) * 20.0
        nf_db = -36.0 + (dn_s / 100.0) * 16.0
        filters.append(f"highpass=f=75,afftdn=nr={nr_db:.1f}:nf={nf_db:.1f}")
    if dereverb and dr_s > 0:
        ratio = 1.6 + (dr_s / 100.0) * 3.0
        thresh = -18.0 - (dr_s / 100.0) * 10.0
        filters.append(f"acompressor=threshold={thresh:.1f}dB:ratio={ratio:.2f}:attack=8:release=110")
    if not filters:
        if vocals_wav != out_clean_wav:
            out_clean_wav.parent.mkdir(parents=True, exist_ok=True)
            out_clean_wav.write_bytes(vocals_wav.read_bytes())
        return out_clean_wav

    cmd = [
        ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(vocals_wav),
        "-af", ",".join(filters),
        "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le",
        str(out_clean_wav),
    ]
    res = subprocess.run(cmd, capture_output=True, check=False, **no_window_kwargs())
    if res.returncode == 0 and out_clean_wav.is_file():
        return out_clean_wav
    out_clean_wav.write_bytes(vocals_wav.read_bytes())
    return out_clean_wav


class Demo98AudioSeparator:
    """DEMO98 AI AUDIO SEPARATOR — Bộ máy tách âm thanh AI thực tế tích hợp UVR & Demucs v4."""

    def __init__(
        self,
        models_root: Path,
        ffmpeg_path: str = "ffmpeg",
        catalog_json: Path | None = None,
    ) -> None:
        self.models_root = Path(models_root)
        self.ffmpeg_path = ffmpeg_path
        self.catalog = UVRModelCatalog(self.models_root, catalog_json=catalog_json)

    def select_best_ready_model(self, mode: str, custom_name: str = "") -> tuple[UVRModelEntry, Path] | None:
        statuses = self.catalog.list_statuses(verify_init=False)
        ready = [(s.entry, s.local_path) for s in statuses if s.status == "ready" and s.local_path is not None]
        if not ready:
            return None

        if mode == "custom" and custom_name:
            for e, p in ready:
                if e.name == custom_name:
                    return e, p

        # Ưu tiên theo chế độ thực tế dựa trên model đã cài đặt
        order_by_mode = {
            "ultra_fast": ["UVR-MDX-NET-Inst_HQ_3.onnx", "UVR-MDX-NET-Inst_HQ_5.onnx", "Kim_Vocal_2.onnx", "htdemucs.onnx"],
            "balanced": ["UVR-MDX-NET-Inst_HQ_5.onnx", "UVR-MDX-NET-Inst_HQ_3.onnx", "Kim_Vocal_2.onnx", "htdemucs.onnx"],
            "high_quality": ["htdemucs.onnx", "UVR-MDX-NET-Inst_HQ_5.onnx", "Kim_Vocal_2.onnx", "UVR-MDX-NET-Inst_HQ_3.onnx"],
            "pro": ["htdemucs.onnx", "Kim_Vocal_2.onnx", "UVR-MDX-NET-Inst_HQ_5.onnx", "UVR-MDX-NET-Inst_HQ_3.onnx"],
            "auto": ["UVR-MDX-NET-Inst_HQ_3.onnx", "Kim_Vocal_2.onnx", "htdemucs.onnx"],
        }
        pref = order_by_mode.get(mode, order_by_mode["auto"])
        for pname in pref:
            for e, p in ready:
                if e.name == pname:
                    return e, p
        return ready[0]

    def separate(
        self,
        media_path: Path,
        out_dir: Path,
        options: SeparationOptions | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> SeparationResult:
        """Tách giọng nói gốc & nhạc nền/hiệu ứng phim bằng model AI thật (giữ nguyên trục thời gian gốc)."""
        opts = options or SeparationOptions()
        out_dir.mkdir(parents=True, exist_ok=True)

        orig_wav = out_dir / "original_audio.wav"
        vocals_wav = out_dir / "vocals.wav"
        bg_wav = out_dir / "background.wav"
        clean_wav = out_dir / "clean_vocals.wav"

        if on_progress:
            on_progress(5, 100, "Đang trích xuất âm thanh gốc từ video...")
        audio, sr = extract_wav_stereo_44k(
            media_path,
            orig_wav,
            ffmpeg_path=self.ffmpeg_path,
            duration_limit_sec=opts.preview_duration_sec,
        )
        dur_sec = audio.shape[1] / float(sr)

        # Tự động AI: phân tích đoạn mẫu thực tế để quyết định có cần bật lọc nhiễu hay không
        eff_mode = opts.mode
        eff_denoise = opts.denoise_ai
        eff_denoise_strength = opts.denoise_strength
        eff_dereverb = opts.dereverb_ai
        eff_dereverb_strength = opts.dereverb_strength

        if eff_mode == "auto":
            analysis = analyze_audio_sample(audio[:, : min(audio.shape[1], sr * 15)], sr=sr)
            eff_mode = analysis.recommended_mode
            if analysis.recommend_denoise:
                eff_denoise = True
                eff_denoise_strength = max(eff_denoise_strength, 65)
        elif eff_mode == "heavy_noise":
            eff_denoise = True
            eff_denoise_strength = max(eff_denoise_strength, 75)
            eff_dereverb = True
            eff_dereverb_strength = max(eff_dereverb_strength, 45)

        chosen = self.select_best_ready_model(eff_mode, opts.custom_model_name)
        if chosen is None:
            raise RuntimeError(
                "Chưa có model tách âm thanh AI nào sẵn sàng trong thư mục `models/audio_sep`. "
                "Vui lòng mở 'AI Model Center' để kiểm tra hoặc tải UVR-MDX-NET / HTDemucs."
            )

        entry, model_path = chosen
        use_gpu = opts.auto_device and opts.device_mode not in ("cpu_only", "low_memory")
        providers, dev_label = get_onnx_providers(use_gpu)

        def _sub_prog(c: int, t: int, m: str) -> None:
            if on_progress:
                pct = 10 + int(round((c / max(1, t)) * 78))
                on_progress(pct, 100, m)

        music_path: Path | None = None
        effects_path: Path | None = None
        has_indep = False

        if entry.arch == "Demucs v4" and entry.backend == "onnxruntime":
            voc, bg, mus, eff = separate_with_htdemucs_onnx(
                audio, model_path, entry, providers, control=control, on_progress=_sub_prog
            )
            write_wav_float32(vocals_wav, voc, sr)
            write_wav_float32(bg_wav, bg, sr)
            if opts.export_stems:
                music_path = write_wav_float32(out_dir / "music.wav", mus, sr)
                effects_path = write_wav_float32(out_dir / "effects.wav", eff, sr)
            has_indep = True
        elif entry.backend == "onnxruntime":
            # Tự động đọc đúng thông số từng model từ mdx_model_data.json (KHÔNG hardcode dùng chung!)
            from core.mdx_model_manager import MDXModelConfigManager

            cfg_mgr = MDXModelConfigManager(self.models_root)
            _, meta, _ = cfg_mgr.resolve_file_metadata(model_path)
            if meta is not None and meta.is_direct_mdx:
                entry = UVRModelEntry(
                    name=entry.name,
                    group=entry.group,
                    arch=meta.architecture,
                    function=entry.function,
                    size_mb=entry.size_mb,
                    sample_rate=entry.sample_rate,
                    primary_stem=meta.primary_stem,
                    backend="onnxruntime",
                    local_rel=entry.local_rel,
                    n_fft=meta.mdx_n_fft_scale_set,
                    dim_f=meta.mdx_dim_f_set,
                    dim_t=meta.resolved_dim_t,  # Đã chuyển đổi lũy thừa 2 đúng 1 lần duy nhất
                    hop_length=entry.hop_length,
                    compensate=meta.compensate,  # Áp dụng compensate đúng 1 lần trong separate_with_mdx_onnx
                )
            voc, bg = separate_with_mdx_onnx(
                audio, model_path, entry, providers, control=control, on_progress=_sub_prog
            )
            write_wav_float32(vocals_wav, voc, sr)
            write_wav_float32(bg_wav, bg, sr)
        else:
            raise RuntimeError(
                f"Model '{entry.name}' yêu cầu backend '{entry.backend}' chưa được cài đặt trong môi trường hiện tại."
            )

        if on_progress:
            on_progress(92, 100, "Đang làm sạch giọng tách (DeNoise / DeReverb)...")
        postprocess_clean_vocals(
            vocals_wav,
            clean_wav,
            denoise=eff_denoise,
            dereverb=eff_dereverb,
            denoise_strength=eff_denoise_strength,
            dereverb_strength=eff_dereverb_strength,
            ffmpeg_path=self.ffmpeg_path,
        )

        # Kiểm định tệp đầu ra tồn tại
        if not vocals_wav.is_file() or not bg_wav.is_file():
            raise RuntimeError("Quá trình tách âm thanh AI không tạo được đủ file vocals.wav và background.wav.")

        if on_progress:
            on_progress(100, 100, f"Tách âm AI hoàn tất ({entry.name} · {dev_label}).")

        return SeparationResult(
            original_audio=orig_wav,
            vocals_wav=vocals_wav,
            background_wav=bg_wav,
            clean_vocals_wav=clean_wav,
            model_used=entry.name,
            backend_used=entry.backend,
            device_used=dev_label,
            sample_rate=sr,
            duration_sec=round(dur_sec, 3),
            has_independent_stems=has_indep,
            music_wav=music_path,
            effects_wav=effects_path,
        )

    def separate_cinematic(
        self,
        media_path: Path,
        out_dir: Path,
        options: SeparationOptions | None = None,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[SeparationResult, str]:
        """AI CINEMATIC AUDIO SEPARATION: ưu tiên model 3-track (Bandit/Bandit v2 -> Dialogue/Music/Effects).

        Nếu chưa có model 3-track sẵn sàng, tự động chuyển sang tách 2-track bảo toàn tối đa nhạc nền & hiệu ứng phim
        (ưu tiên UVR-MDX-NET-Inst_HQ_3/5 hoặc HTDemucs) và thông báo giới hạn rõ ràng.
        """
        from core.mdx_model_manager import MDXModelConfigManager

        opts = options or SeparationOptions(mode="balanced", prioritize_sfx=True)
        mgr = MDXModelConfigManager(self.models_root)
        recs = mgr.build_model_center_records()
        ready_bandit = [r for r in recs if r.role_category == "cinematic_dialogue" and r.compat_status == "ready"]

        if ready_bandit:
            opts.mode = "custom"
            opts.custom_model_name = ready_bandit[0].name
            res = self.separate(media_path, out_dir, options=opts, control=control, on_progress=on_progress)
            return res, f"Đã chạy AI Cinematic 3-track bằng {ready_bandit[0].name}."

        # Chưa có model Bandit 3-track -> dùng tách 2-track ưu tiên giữ hiệu ứng môi trường & báo rõ giới hạn
        opts.mode = "balanced"
        res = self.separate(media_path, out_dir, options=opts, control=control, on_progress=on_progress)
        note = (
            f"Chưa có model 3-track Bandit/Bandit v2 sẵn sàng — đã tự động chuyển sang tách 2-track bằng {res.model_used} "
            "(bảo toàn tối đa nhạc nền & hiệu ứng phim trong track background.wav)."
        )
        return res, note

    def separate_ensemble(
        self,
        media_path: Path,
        out_dir: Path,
        model_names: list[str],
        weights: list[float] | None = None,
        method: str = "weighted_average",  # weighted_average | median | spectral
        preview_duration_sec: float = 0.0,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> SeparationResult:
        """AI ENSEMBLE: kết hợp nhiều model tương thích với đồng bộ sample rate, số mẫu, kênh & loại stem."""
        if not model_names:
            raise ValueError("Cần chọn ít nhất 1 model cho chế độ AI Ensemble.")

        out_dir.mkdir(parents=True, exist_ok=True)
        orig_wav = out_dir / "original_audio.wav"
        audio, sr = extract_wav_stereo_44k(
            media_path, orig_wav, ffmpeg_path=self.ffmpeg_path, duration_limit_sec=preview_duration_sec
        )
        target_len = audio.shape[1]

        voc_list: list[np.ndarray] = []
        bg_list: list[np.ndarray] = []
        used_names: list[str] = []
        eff_weights: list[float] = []
        raw_w = weights if (weights and len(weights) == len(model_names)) else [1.0] * len(model_names)

        for idx, (mname, w_val) in enumerate(zip(model_names, raw_w)):
            if control is not None:
                control.check_point()
            sub_dir = out_dir / f"ens_{idx}_{mname.replace('.', '_')[:24]}"
            sub_opts = SeparationOptions(mode="custom", custom_model_name=mname, preview_duration_sec=preview_duration_sec)

            def _p(c: int, t: int, m: str, i: int = idx) -> None:
                if on_progress:
                    base = int((i / len(model_names)) * 90)
                    span = int((1 / len(model_names)) * 90)
                    on_progress(base + int((c / max(1, t)) * span), 100, f"[Ensemble {i + 1}/{len(model_names)}] {m}")

            sub_res = self.separate(media_path, sub_dir, options=sub_opts, control=control, on_progress=_p)
            v_arr, _ = read_wav_float32(sub_res.vocals_wav)
            b_arr, _ = read_wav_float32(sub_res.background_wav)

            # Đồng bộ tuyệt đối số mẫu về target_len trước khi kết hợp
            def _align(a: np.ndarray) -> np.ndarray:
                if a.shape[1] > target_len:
                    return a[:, :target_len]
                if a.shape[1] < target_len:
                    return np.pad(a, ((0, 0), (0, target_len - a.shape[1])))
                return a

            voc_list.append(_align(v_arr))
            bg_list.append(_align(b_arr))
            used_names.append(sub_res.model_used)
            eff_weights.append(max(0.01, float(w_val)))

        w_norm = np.array(eff_weights, dtype=np.float32)
        w_norm /= float(np.sum(w_norm))

        def _combine(arrays: list[np.ndarray]) -> np.ndarray:
            if len(arrays) == 1:
                return arrays[0]
            stack = np.stack(arrays, axis=0)  # (M, 2, N)
            if method == "median":
                return np.median(stack, axis=0).astype(np.float32)
            if method == "spectral":
                # Spectral Ensemble: kết hợp phổ biên độ theo trọng số & giữ pha trung bình không méo thời gian
                out = np.zeros((2, target_len), dtype=np.float32)
                for ch in range(2):
                    specs = np.stack([np.fft.rfft(a[ch]) for a in arrays], axis=0)
                    mag = np.tensordot(w_norm, np.abs(specs), axes=([0], [0]))
                    avg_cplx = np.tensordot(w_norm, specs, axes=([0], [0]))
                    phase = np.angle(avg_cplx)
                    out[ch] = np.fft.irfft(mag * np.exp(1j * phase), n=target_len).astype(np.float32)
                return out
            # Mặc định: Weighted Average
            return np.tensordot(w_norm, stack, axes=([0], [0])).astype(np.float32)

        comb_voc = _combine(voc_list)
        comb_bg = _combine(bg_list)

        voc_wav = write_wav_float32(out_dir / "vocals.wav", comb_voc, sr)
        bg_wav = write_wav_float32(out_dir / "background.wav", comb_bg, sr)
        clean_wav = postprocess_clean_vocals(voc_wav, out_dir / "clean_vocals.wav", denoise=True, ffmpeg_path=self.ffmpeg_path)

        if on_progress:
            on_progress(100, 100, f"Hoàn tất AI Ensemble ({method}): {' + '.join(used_names)}")

        return SeparationResult(
            original_audio=orig_wav,
            vocals_wav=voc_wav,
            background_wav=bg_wav,
            clean_vocals_wav=clean_wav,
            model_used=f"Ensemble[{method}]({' + '.join(used_names)})",
            backend_used="onnxruntime",
            device_used=get_onnx_providers(True)[1],
            sample_rate=sr,
            duration_sec=round(target_len / float(sr), 3),
        )


def mix_dub_with_separated_tracks(
    dub_vi_wav: Path,
    background_wav: Path,
    output_wav: Path,
    orig_vocals_wav: Path | None = None,
    vi_voice_pct: int = 100,
    orig_voice_pct: int = 0,
    background_pct: int = 35,
    master_pct: int = 100,
    ducking_enabled: bool = True,
    normalize_lufs: bool = True,
    target_lufs: float = -16.0,
    anti_clipping: bool = True,
    ffmpeg_path: str = "ffmpeg",
) -> Path:
    """Trộn âm thanh chuẩn phòng thu theo công thức:
    FINAL = VIETNAMESE_VOICE + BACKGROUND_AUDIO + OPTIONAL_ORIGINAL_VOCALS
    (KHÔNG bao giờ cộng lại toàn bộ audio gốc gây nhân đôi nhạc nền!).
    """
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    v_chk = validate_audio_signal(dub_vi_wav, ffmpeg_path=ffmpeg_path)
    if not v_chk.valid:
        raise RuntimeError(f"Track giọng lồng tiếng Việt không hợp lệ: {v_chk.reason}")

    vi_vol = max(0.0, vi_voice_pct / 100.0)
    bg_vol = max(0.0, background_pct / 100.0)
    ov_vol = max(0.0, orig_voice_pct / 100.0)
    m_vol = max(0.0, master_pct / 100.0)

    cmd = [ffmpeg_path, "-y", "-hide_banner", "-loglevel", "error", "-i", str(dub_vi_wav)]
    fc: list[str] = [f"[0:a]aresample=48000,aformat=channel_layouts=stereo,volume={vi_vol:.3f},asplit=2[vi_m][vi_sc]"]
    mix_inputs = ["[vi_m]"]
    idx = 1

    if background_wav.is_file() and bg_vol > 0.001:
        cmd.extend(["-i", str(background_wav)])
        fc.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={bg_vol:.3f}[bg_raw]")
        if ducking_enabled:
            fc.append("[bg_raw][vi_sc]sidechaincompress=threshold=0.02:ratio=4.5:attack=25:release=260[bg_duck]")
            mix_inputs.append("[bg_duck]")
        else:
            mix_inputs.append("[bg_raw]")
        idx += 1

    if orig_vocals_wav and orig_vocals_wav.is_file() and ov_vol > 0.001:
        cmd.extend(["-i", str(orig_vocals_wav)])
        fc.append(f"[{idx}:a]aresample=48000,aformat=channel_layouts=stereo,volume={ov_vol:.3f}[ov_raw]")
        mix_inputs.append("[ov_raw]")
        idx += 1

    if len(mix_inputs) > 1:
        fc.append(f"{''.join(mix_inputs)}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0[mixed]")
    else:
        fc.append("[vi_m]acopy[mixed]")

    post_chain: list[str] = [f"volume={m_vol:.3f}"]
    if normalize_lufs:
        post_chain.append(f"loudnorm=I={target_lufs:.1f}:TP=-1.0:LRA=11")
    if anti_clipping:
        post_chain.append("alimiter=limit=0.95:attack=5:release=50")
    fc.append(f"[mixed]{','.join(post_chain)}[aout]")

    cmd.extend([
        "-filter_complex", ";".join(fc),
        "-map", "[aout]",
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        str(output_wav),
    ])
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **no_window_kwargs())
    if res.returncode != 0 or not output_wav.is_file():
        raise RuntimeError(f"Lỗi trộn âm thanh AI: {res.stderr.strip()[:250]}")

    out_chk = validate_audio_signal(output_wav, ffmpeg_path=ffmpeg_path)
    if not out_chk.valid:
        raise RuntimeError(f"Bản phối âm cuối không hợp lệ: {out_chk.reason}")
    return output_wav
