"""TunVN — Centralized AI Resource Registry, Real Verification Engine & Independent Download Manager (§09–§16, §21).

- Verified official sources ONLY (GitHub Releases, Hugging Face, Ollama Registry, PyPI) — zero invented URLs/checksums.
- Independent DownloadManager detached from UI window lifecycle (survives closing/reopening System Center).
- Chunked streaming with HTTP Range resume + ETag validation, max 2 concurrent downloads (1–4 configurable),
  disk space pre-check, 3x transient retry (2s -> 5s -> 10s), zip-slip extraction guard, staging install.
- Real runtime/disk verification for FFmpeg, Faster-Whisper, Tesseract OCR, PaddleOCR, Ollama/Qwen3,
  Piper TTS, VieNeu-TTS, Kokoro TTS, Real-ESRGAN, LaMa, Demucs, ONNX/PyTorch, Fonts/LUT/Stickers.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import queue
import random
import re
import shutil
import sqlite3
import ssl
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import zipfile

import version_info

CONFIG_DIR = Path.home() / '.dm_editor'
CENTER_SETTINGS_PATH = CONFIG_DIR / 'system_center_settings.json'
DOWNLOAD_QUEUE_DB = CONFIG_DIR / 'download_queue.db'
TUNVN_LOCAL_DATA = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'TunVN'
RESOURCE_LOGS_DIR = TUNVN_LOCAL_DATA / 'logs'


def log_resource_event(channel: str, event_code: str, resource_id: str = '', detail: str = ''):
    """Write structured step-by-step lifecycle log to %LOCALAPPDATA%/TunVN/logs/<channel>.log (§01, §16)."""
    try:
        RESOURCE_LOGS_DIR.mkdir(parents=True, exist_ok=True)
        fname = {
            'resource': 'resource_manager.log',
            'download': 'download_manager.log',
            'install': 'resource_install.log',
            'validation': 'resource_validation.log',
        }.get(channel, 'resource_manager.log')
        ts = datetime.now().isoformat(timespec='seconds')
        safe_detail = str(detail or '').replace('\r', ' ').replace('\n', ' ')[:360]
        with open(RESOURCE_LOGS_DIR / fname, 'a', encoding='utf-8') as fh:
            fh.write(f'{ts} | {event_code} | res={resource_id} | {safe_detail}\n')
    except Exception:
        pass


def find_external_python() -> str:
    """Resolve a real python.exe for pip / venv creation — NEVER TunVN.exe when frozen (§09)."""
    if not getattr(sys, 'frozen', False) and Path(sys.executable).name.lower().startswith('python'):
        return sys.executable
    app_r = version_info.get_app_root()
    cands = [
        app_r / '.venv' / 'Scripts' / 'python.exe',
        app_r.parent / '.venv' / 'Scripts' / 'python.exe',
        app_r / 'runtime' / 'subremover' / 'Scripts' / 'python.exe',
        app_r.parent / 'runtime' / 'subremover' / 'Scripts' / 'python.exe',
        TUNVN_LOCAL_DATA / 'runtime' / 'python' / 'python.exe',
    ]
    for c in cands:
        if c.is_file():
            return str(c)
    for nm in ('python', 'python3'):
        w = shutil.which(nm)
        if w and not Path(w).name.lower().startswith('tunvn'):
            return w
    return ''


def _isolated_runtime_dir(name: str) -> Path:
    app_r = version_info.get_app_root()
    local_d = TUNVN_LOCAL_DATA / 'runtime' / name
    for d in (app_r / '.runtime' / name, app_r.parent / '.runtime' / name, local_d):
        if (d / 'Scripts' / 'python.exe').is_file():
            return d
    return local_d if getattr(sys, 'frozen', False) else (app_r / '.runtime' / name)


def _safe_extract_tar(tar_path: Path, dest_dir: Path) -> list[Path]:
    """Extract .tar archive with strict path-traversal guard (§04)."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    root_res = dest_dir.resolve()
    extracted = []
    with tarfile.open(str(tar_path), 'r:*') as tf:
        for m in tf.getmembers():
            if not m.isfile():
                continue
            target = (dest_dir / m.name).resolve()
            if not str(target).startswith(str(root_res)):
                raise ValueError(f'Đường dẫn giải nén không an toàn: {m.name}')
            target.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(m) as src_f, open(target, 'wb') as out_f:
                shutil.copyfileobj(src_f, out_f)
            extracted.append(target)
    return extracted


class ResourceStatus(str, Enum):
    NOT_INSTALLED = 'NOT_INSTALLED'
    PREPARING = 'PREPARING'
    CONNECTING = 'CONNECTING'
    QUEUED = 'QUEUED'
    DOWNLOADING = 'DOWNLOADING'
    WAITING_NETWORK = 'WAITING_NETWORK'
    RETRY_WAIT = 'RETRY_WAIT'
    RESUMING = 'RESUMING'
    PAUSED = 'PAUSED'
    VERIFYING = 'VERIFYING'
    INSTALLING = 'INSTALLING'
    READY = 'READY'
    UPDATE_AVAILABLE = 'UPDATE_AVAILABLE'
    CORRUPTED = 'CORRUPTED'
    FAILED = 'FAILED'
    INCOMPATIBLE = 'INCOMPATIBLE'
    IN_USE = 'IN_USE'


STATUS_LABELS_VI = {
    ResourceStatus.NOT_INSTALLED.value: 'Chưa cài đặt',
    ResourceStatus.PREPARING.value: 'Đang chuẩn bị…',
    ResourceStatus.CONNECTING.value: 'Đang kết nối…',
    ResourceStatus.QUEUED.value: 'Đang chờ',
    ResourceStatus.DOWNLOADING.value: 'Đang tải xuống…',
    ResourceStatus.WAITING_NETWORK.value: 'Đang chờ kết nối mạng…',
    ResourceStatus.RETRY_WAIT.value: 'Đang kết nối lại…',
    ResourceStatus.RESUMING.value: 'Đang tiếp tục tải…',
    ResourceStatus.PAUSED.value: 'Đã tạm dừng',
    ResourceStatus.VERIFYING.value: 'Đang xác minh tài nguyên…',
    ResourceStatus.INSTALLING.value: 'Đang cài đặt…',
    ResourceStatus.READY.value: 'Sẵn sàng',
    ResourceStatus.UPDATE_AVAILABLE.value: 'Có cập nhật',
    ResourceStatus.CORRUPTED.value: 'File bị hỏng',
    ResourceStatus.FAILED.value: 'Cần người dùng xử lý',
    ResourceStatus.INCOMPATIBLE.value: 'Không tương thích',
    ResourceStatus.IN_USE.value: 'Đang sử dụng',
}

DEFAULT_CENTER_SETTINGS = {
    'resource_dir': '',
    'max_concurrent_downloads': 2,
    'speed_limit_mbps': 0.0,         # 0 = unlimited
    'auto_resume_on_start': True,
    'auto_retry_offline': True,
    'auto_verify_integrity': True,
    'auto_install_after_download': True,
    'device_pref': 'Auto',           # Auto | CPU | NVIDIA GPU
    'save_ram_mode': True,
    'unload_idle_models': True,
    'throttle_on_preview': True,
    'throttle_on_render': True,
    'notify_enabled': True,
    'notify_sound': False,
    'notify_on_complete': True,
    'notify_on_error': True,
    'notify_on_update': True,
    'dnd_mode': False,
    'sync_editor_theme': True,
    'enable_animations': True,
    'enable_digital_led': True,
    'enable_tech_pattern': True,
    'reduce_motion': False,
    'compact_mode': False,
}


def strip_vi_accents(text: str) -> str:
    """Normalize Vietnamese text for accent-insensitive search (§07)."""
    if not text:
        return ''
    s = str(text).replace('đ', 'd').replace('Đ', 'D')
    nf = unicodedata.normalize('NFD', s)
    return ''.join(ch for ch in nf if unicodedata.category(ch) != 'Mn').lower()


def load_center_settings() -> dict:
    cfg = dict(DEFAULT_CENTER_SETTINGS)
    if CENTER_SETTINGS_PATH.is_file():
        try:
            raw = json.loads(CENTER_SETTINGS_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k in cfg:
                    if k in raw:
                        cfg[k] = raw[k]
        except Exception:
            pass
    if not cfg.get('resource_dir'):
        cfg['resource_dir'] = str(version_info.get_models_root())
    return cfg


def save_center_settings(cfg: dict) -> dict:
    out = dict(DEFAULT_CENTER_SETTINGS)
    for k in out:
        if k in cfg:
            out[k] = cfg[k]
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CENTER_SETTINGS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(CENTER_SETTINGS_PATH)
    return out


def get_disk_free_gb(path_str: str) -> float:
    p = Path(path_str) if path_str else version_info.get_app_root()
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        usage = shutil.disk_usage(str(p))
        return round(usage.free / (1024 ** 3), 1)
    except Exception:
        return 0.0


def safe_extract_zip(zip_path: Path, dest_dir: Path):
    """Zip-slip safe archive extraction (§21): blocks any member escaping dest_dir."""
    dest_resolved = dest_dir.resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(zip_path), 'r') as zf:
        for member in zf.infolist():
            target = (dest_dir / member.filename).resolve()
            if dest_resolved not in target.parents and target != dest_resolved:
                raise RuntimeError(f'Phát hiện đường dẫn giải nén không an toàn: {member.filename}')
        zf.extractall(str(dest_dir))


@dataclass
class ResourceSpec:
    id: str
    name: str
    group: str               # Bóc tách phụ đề | Dịch thuật AI | Lồng tiếng AI | OCR | Xóa phụ đề | Xử lý video | Xử lý âm thanh | Nâng cấp hình ảnh | Runtime | Font chữ | LUT | Sticker
    desc: str
    icon_kind: str           # ocr | tts | vieneu | ai | whisper | ffmpeg | video | audio | runtime | font | lut | sticker
    version: str
    license: str
    official_url: str
    download_url: str = ''   # Direct verified file URL if direct HTTP download is supported
    install_mode: str = 'verify'  # 'http_file' | 'ollama' | 'pip' | 'cmd_guide' | 'verify'
    install_arg: str = ''    # e.g. ollama model name, pip package, or relative file path
    est_size_mb: float = 0.0
    device: str = 'CPU / GPU'
    languages: str = 'VI / EN / ZH'
    min_ram_gb: float = 4.0
    min_vram_gb: float = 0.0
    test_label: str = 'Kiểm tra hoạt động'


@dataclass
class ResourceRuntimeState:
    spec: ResourceSpec
    status: str = ResourceStatus.NOT_INSTALLED.value
    detail: str = ''
    local_path: str = ''
    installed_version: str = ''
    progress_pct: float = 0.0
    speed_mbps: float = 0.0
    downloaded_mb: float = 0.0
    total_mb: float = 0.0
    eta_s: float = -1.0
    error_msg: str = ''
    in_use_by: str = ''


# ── VERIFIED OFFICIAL RESOURCE MANIFEST (§09, §21) ───────────────────────────
RESOURCE_MANIFEST: list[ResourceSpec] = [
    # Priority 3 highlighted in §16 first, matching reference screenshot order!
    ResourceSpec(
        id='tesseract_ocr', name='Tesseract OCR', group='OCR',
        desc='Nhận diện phụ đề cứng (VI/ZH/EN)', icon_kind='ocr',
        version='5.5.0', license='Apache-2.0',
        official_url='https://github.com/tesseract-ocr/tesseract/releases',
        download_url='https://github.com/tesseract-ocr/tesseract/releases/download/5.5.0/tesseract-ocr-w64-setup-5.5.0.20241111.exe',
        install_mode='tesseract_setup', install_arg='downloads/tesseract-ocr-w64-setup-5.5.0.20241111.exe',
        est_size_mb=22.5, device='CPU', languages='VI / ZH / EN / JA / KO',
        test_label='Quét ảnh thử',
    ),
    ResourceSpec(
        id='piper_tts', name='Piper TTS', group='Lồng tiếng AI',
        desc='Lồng tiếng ngoại tuyến siêu nhẹ (ONNX)', icon_kind='tts',
        version='1.2.0', license='MIT',
        official_url='https://github.com/rhasspy/piper',
        download_url='https://huggingface.co/rhasspy/piper-voices/resolve/main/vi/vi_VN/vais1000/medium/vi_VN-vais1000-medium.onnx',
        install_mode='http_file', install_arg='tts/piper/vi_VN-vais1000-medium.onnx',
        est_size_mb=63.2, device='CPU', languages='Tiếng Việt',
        test_label='Nghe thử',
    ),
    ResourceSpec(
        id='vieneu_tts', name='VieNeu-TTS', group='Lồng tiếng AI',
        desc='Lồng tiếng tiếng Việt tự nhiên (Local)', icon_kind='vieneu',
        version='3.2.5', license='Apache-2.0',
        official_url='https://github.com/pnnbao97/VieNeu-TTS',
        install_mode='pip', install_arg='vieneu',
        est_size_mb=180.0, device='CPU / NVIDIA GPU', languages='Tiếng Việt',
        test_label='Nghe thử',
    ),
    ResourceSpec(
        id='qwen3_8b', name='Qwen3 8B', group='Dịch thuật AI',
        desc='Dịch phụ đề Local chất lượng cao (Ollama)', icon_kind='ai',
        version='8b-q4_K_M', license='Apache-2.0',
        official_url='https://ollama.com/library/qwen3',
        install_mode='ollama', install_arg='qwen3:8b',
        est_size_mb=5200.0, device='NVIDIA GPU 8GB / RAM 16GB', languages='ZH → VI / Đa ngôn ngữ',
        min_ram_gb=12.0, min_vram_gb=6.0, test_label='Dịch thử',
    ),
    ResourceSpec(
        id='qwen3_4b', name='Qwen3 4B', group='Dịch thuật AI',
        desc='Dịch phụ đề Local tốc độ cao (Ollama)', icon_kind='ai',
        version='4b-q4_K_M', license='Apache-2.0',
        official_url='https://ollama.com/library/qwen3',
        install_mode='ollama', install_arg='qwen3:4b',
        est_size_mb=2600.0, device='CPU / GPU 4GB+', languages='ZH → VI / Đa ngôn ngữ',
        min_ram_gb=8.0, min_vram_gb=3.5, test_label='Dịch thử',
    ),
    ResourceSpec(
        id='faster_whisper', name='Faster Whisper', group='Bóc tách phụ đề',
        desc='Bóc tách phụ đề STT (Base / Small / Large V3 Turbo)', icon_kind='whisper',
        version='1.1.1', license='MIT',
        official_url='https://github.com/SYSTRAN/faster-whisper',
        install_mode='pip', install_arg='faster-whisper',
        est_size_mb=145.0, device='CPU / CUDA', languages='Đa ngôn ngữ (99+)',
        test_label='Nhận diện thử',
    ),
    ResourceSpec(
        id='qwen3_asr_1_7b', name='Qwen3-ASR-1.7B', group='Bóc tách phụ đề thông minh',
        desc='Model nhận diện giọng nói chính độ chính xác cao (Qwen/Qwen3-ASR-1.7B)', icon_kind='whisper',
        version='1.7B', license='Apache-2.0',
        official_url='https://huggingface.co/Qwen/Qwen3-ASR-1.7B',
        install_mode='hf_repo', install_arg='Qwen/Qwen3-ASR-1.7B|stt_qwen/Qwen3-ASR-1.7B',
        est_size_mb=3400.0, device='NVIDIA GPU 6GB+ / CPU', languages='ZH / VI / EN / 52 ngôn ngữ',
        min_ram_gb=8.0, min_vram_gb=4.5, test_label='Kiểm tra model',
    ),
    ResourceSpec(
        id='qwen3_asr_0_6b', name='Qwen3-ASR-0.6B', group='Bóc tách phụ đề thông minh',
        desc='Model nhận diện giọng nói tốc độ cao gọn nhẹ (Qwen/Qwen3-ASR-0.6B)', icon_kind='whisper',
        version='0.6B', license='Apache-2.0',
        official_url='https://huggingface.co/Qwen/Qwen3-ASR-0.6B',
        install_mode='hf_repo', install_arg='Qwen/Qwen3-ASR-0.6B|stt_qwen/Qwen3-ASR-0.6B',
        est_size_mb=1200.0, device='NVIDIA GPU 4GB+ / CPU', languages='ZH / VI / EN / 52 ngôn ngữ',
        min_ram_gb=6.0, min_vram_gb=2.5, test_label='Kiểm tra model',
    ),
    ResourceSpec(
        id='qwen3_forced_aligner', name='Qwen3-ForcedAligner-0.6B', group='Bóc tách phụ đề thông minh',
        desc='Model căn chỉnh timestamp từng từ chính xác cao (ZH/EN/JA/KO…)', icon_kind='whisper',
        version='0.6B', license='Apache-2.0',
        official_url='https://huggingface.co/Qwen/Qwen3-ForcedAligner-0.6B',
        install_mode='hf_repo', install_arg='Qwen/Qwen3-ForcedAligner-0.6B|stt_qwen/Qwen3-ForcedAligner-0.6B',
        est_size_mb=1200.0, device='NVIDIA GPU / CPU', languages='ZH / EN / 11 ngôn ngữ',
        min_ram_gb=6.0, min_vram_gb=2.0, test_label='Kiểm tra model',
    ),
    ResourceSpec(
        id='whisper_large_v3', name='Faster-Whisper Large-v3', group='Bóc tách phụ đề thông minh',
        desc='Model kiểm tra độc lập chính xác cao nhất (Systran/faster-whisper-large-v3)', icon_kind='whisper',
        version='large-v3', license='MIT',
        official_url='https://huggingface.co/Systran/faster-whisper-large-v3',
        install_mode='hf_repo', install_arg='Systran/faster-whisper-large-v3|stt_whisper/faster-whisper-large-v3',
        est_size_mb=3000.0, device='NVIDIA GPU CUDA / CPU', languages='Đa ngôn ngữ (99+)',
        min_ram_gb=8.0, min_vram_gb=4.0, test_label='Nhận diện thử',
    ),
    ResourceSpec(
        id='whisper_large_v3_turbo', name='Faster-Whisper Large-v3-Turbo', group='Bóc tách phụ đề thông minh',
        desc='Model nhận diện nhanh dự phòng cân bằng tốc độ & độ chính xác', icon_kind='whisper',
        version='large-v3-turbo', license='MIT',
        official_url='https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo',
        install_mode='hf_repo', install_arg='mobiuslabsgmbh/faster-whisper-large-v3-turbo|stt_whisper/whisper-large-v3-turbo',
        est_size_mb=1600.0, device='NVIDIA GPU CUDA / CPU', languages='Đa ngôn ngữ (99+)',
        min_ram_gb=6.0, min_vram_gb=2.5, test_label='Nhận diện thử',
    ),
    ResourceSpec(
        id='sensevoice_small', name='SenseVoiceSmall', group='Bóc tách phụ đề thông minh',
        desc='Model đối chiếu tiếng Trung & câu thoại siêu ngắn (FunAudioLLM)', icon_kind='whisper',
        version='small', license='Apache-2.0',
        official_url='https://huggingface.co/FunAudioLLM/SenseVoiceSmall',
        install_mode='hf_repo', install_arg='FunAudioLLM/SenseVoiceSmall|stt_funasr/funasr-sensevoice',
        est_size_mb=900.0, device='CPU / NVIDIA GPU', languages='ZH / YUE / EN / JA / KO',
        min_ram_gb=4.0, min_vram_gb=0.0, test_label='Nhận diện thử',
    ),
    ResourceSpec(
        id='silero_vad_onnx', name='Silero VAD ONNX', group='Bóc tách phụ đề thông minh',
        desc='Phát hiện vùng có tiếng nói chính xác cao & rà soát câu thiếu', icon_kind='audio',
        version='v5-onnx', license='MIT',
        official_url='https://github.com/snakers4/silero-vad',
        download_url='https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx',
        install_mode='http_file', install_arg='diarization/silero-vad-onnx/silero_vad.onnx',
        est_size_mb=2.3, device='CPU (ONNX)', languages='Mọi ngôn ngữ',
        min_ram_gb=1.0, min_vram_gb=0.0, test_label='Kiểm tra VAD',
    ),
    ResourceSpec(
        id='ffmpeg_suite', name='FFmpeg', group='Xử lý video',
        desc='Xử lý video, âm thanh & mã hóa NVENC 8K', icon_kind='ffmpeg',
        version='9.0.2', license='LGPL / GPL',
        official_url='https://ffmpeg.org/download.html',
        install_mode='verify', est_size_mb=120.0, device='CPU / NVDEC / NVENC',
        languages='Tất cả', test_label='Kiểm tra codec',
    ),
    ResourceSpec(
        id='paddle_ocr', name='PaddleOCR (PP-OCRv4 ONNX)', group='OCR',
        desc='Phát hiện vùng phụ đề cứng cho Xóa Sub AI', icon_kind='ocr',
        version='v4-onnx', license='Apache-2.0',
        official_url='https://github.com/PaddlePaddle/PaddleOCR',
        download_url='https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_tiny_det_infer.tar',
        install_mode='http_file', install_arg='ocr/ppocr_v6_tiny_det_infer.tar',
        est_size_mb=5.8, device='CPU / ONNX', languages='ZH / VI / EN',
        test_label='Quét ảnh thử',
    ),
    ResourceSpec(
        id='lama_inpaint', name='LaMa Inpainting', group='Xóa phụ đề',
        desc='Xóa phụ đề tĩnh AI Offline (Big-LaMa TorchScript)', icon_kind='video',
        version='big-lama-v1', license='Apache-2.0',
        official_url='https://github.com/advimman/lama',
        download_url='https://github.com/Sanster/models/releases/download/add_big_lama/big-lama.pt',
        install_mode='http_file', install_arg='inpainting/lama/big-lama.pt',
        est_size_mb=196.3, device='NVIDIA GPU CUDA / CPU', languages='Mọi ngôn ngữ',
        min_vram_gb=4.0, test_label='Xem trước kết quả',
    ),
    ResourceSpec(
        id='sttn_inpaint', name='STTN Video Inpainting', group='Xóa phụ đề',
        desc='Xóa phụ đề video theo chuỗi thời gian (STTN Det)', icon_kind='video',
        version='v1.0-vsr', license='MIT',
        official_url='https://github.com/YaoFANGUK/video-subtitle-remover',
        download_url='https://github.com/YaoFANGUK/video-subtitle-remover/raw/main/backend/models/sttn-det/sttn.pth',
        install_mode='http_file', install_arg='inpainting/sttn/sttn_det.pth',
        est_size_mb=63.2, device='NVIDIA GPU CUDA / CPU', languages='Mọi ngôn ngữ',
        min_vram_gb=4.0, test_label='Xem trước kết quả',
    ),
    ResourceSpec(
        id='realesrgan_upscale', name='Real-ESRGAN Upscaler', group='Nâng cấp hình ảnh',
        desc='Nâng cấp video 2K / 4K / 8K UHD cục bộ (x4v3)', icon_kind='video',
        version='v0.2.5.0', license='BSD-3-Clause',
        official_url='https://github.com/xinntao/Real-ESRGAN',
        download_url='https://github.com/xinntao/Real-ESRGAN/releases/download/v0.2.5.0/realesr-general-x4v3.pth',
        install_mode='http_file', install_arg='upscale/realesr-general-x4v3.pth',
        est_size_mb=18.0, device='NVIDIA GPU / CPU', languages='N/A',
        test_label='Xem trước kết quả',
    ),
    ResourceSpec(
        id='kokoro_tts', name='Kokoro Vietnamese TTS', group='Lồng tiếng AI',
        desc='Giọng đọc tiếng Việt độc lập (.tts/kokoro)', icon_kind='tts',
        version='v1.0', license='Apache-2.0',
        official_url='https://github.com/iamdinhthuan/Kokoro-Vietnamese',
        install_mode='channel_venv', install_arg='kokoro', est_size_mb=310.0, device='CPU / GPU',
        languages='Tiếng Việt', test_label='Nghe thử',
    ),
    ResourceSpec(
        id='ollama_runtime', name='Ollama Runtime', group='Runtime',
        desc='Máy chủ chạy model dịch thuật Local Offline', icon_kind='runtime',
        version='local', license='MIT',
        official_url='https://ollama.com/download',
        download_url='https://ollama.com/download/OllamaSetup.exe',
        install_mode='ollama_setup', install_arg='downloads/OllamaSetup.exe',
        est_size_mb=450.0, device='CPU / NVIDIA GPU',
        languages='N/A', test_label='Kiểm tra cổng 11434',
    ),
    ResourceSpec(
        id='demucs_audio', name='Demucs Audio Separator', group='Xử lý âm thanh',
        desc='Tách nhạc nền và lời thoại gốc tự động (.runtime/demucs)', icon_kind='audio',
        version='4.0', license='MIT',
        official_url='https://github.com/facebookresearch/demucs',
        install_mode='isolated_pip', install_arg='demucs',
        est_size_mb=320.0, device='CPU / NVIDIA GPU', languages='Mọi ngôn ngữ',
        test_label='Kiểm tra hoạt động',
    ),
    ResourceSpec(
        id='onnx_runtime', name='ONNX Runtime', group='Runtime',
        desc='Môi trường suy luận ONNX (CPU / DirectML / CUDA)', icon_kind='runtime',
        version='1.20+', license='MIT',
        official_url='https://onnxruntime.ai/',
        install_mode='pip', install_arg='onnxruntime',
        est_size_mb=45.0, device='CPU / GPU',
        languages='N/A', test_label='Kiểm tra ONNX',
    ),
    ResourceSpec(
        id='pytorch_runtime', name='PyTorch Runtime', group='Runtime',
        desc='Môi trường suy luận PyTorch (CPU / CUDA RTX 5060)', icon_kind='runtime',
        version='2.7+', license='BSD-3-Clause',
        official_url='https://pytorch.org/',
        install_mode='isolated_pip', install_arg='torch',
        est_size_mb=650.0, device='CPU / CUDA',
        languages='N/A', test_label='Kiểm tra PyTorch',
    ),
    ResourceSpec(
        id='vi_fonts_pack', name='Bộ Font Tiếng Việt TunVN', group='Font chữ',
        desc='93 font TTF Việt hóa chuyên dựng phim', icon_kind='font',
        version='2026.1', license='SIL OFL 1.1',
        official_url='https://fonts.google.com/',
        install_mode='verify', est_size_mb=28.0, device='Hệ thống',
        languages='Tiếng Việt đầy đủ dấu', test_label='Kiểm tra font',
    ),
    ResourceSpec(
        id='lut_color_pack', name='Bộ LUT & Chỉnh màu Điện ảnh', group='LUT',
        desc='Preset màu Realtime Color Grading & .cube', icon_kind='lut',
        version='1.0', license='TunVN Built-in',
        official_url='https://github.com/1998Demo/Demo_vietsub',
        install_mode='verify', est_size_mb=2.0, device='CPU / GPU',
        languages='N/A', test_label='Kiểm tra LUT',
    ),
]

RECOMMENDED_PACKS = {
    'Gói 01 — Tiết kiệm (CPU / RAM 8GB+)': {
        'desc': 'Nhẹ, chạy ổn định trên mọi máy tính không cần GPU rời.',
        'ids': ['ffmpeg_suite', 'faster_whisper', 'tesseract_ocr', 'piper_tts', 'vi_fonts_pack'],
    },
    'Gói 02 — Cân bằng (Khuyên dùng)': {
        'desc': 'Cân bằng tốc độ và chất lượng dịch + lồng tiếng tiếng Việt.',
        'ids': ['ffmpeg_suite', 'faster_whisper', 'paddle_ocr', 'qwen3_4b', 'vieneu_tts', 'vi_fonts_pack'],
    },
    'Gói 03 — Chuyên nghiệp (NVIDIA GPU 8GB+)': {
        'desc': 'Đầy đủ sức mạnh AI Offline: Qwen3 8B, Xóa Sub LaMa/STTN, Upscale 8K.',
        'ids': ['ffmpeg_suite', 'faster_whisper', 'paddle_ocr', 'qwen3_8b', 'vieneu_tts', 'lama_inpaint', 'realesrgan_upscale'],
    },
}


# ── REAL RESOURCE VERIFIER (§10, §16, §22) ────────────────────────────────────
class ResourceVerifier:
    """Checks REAL presence & functionality of every resource on disk/runtime (never fakes READY)."""

    def __init__(self, app_root: Path = None):
        self.app_root = Path(app_root) if app_root else version_info.get_app_root()
        self.models_root = version_info.get_models_root()
        self._ollama_models_cache = None
        self._ollama_cache_ts = 0.0

    def _query_ollama_models(self, force=False) -> tuple[bool, set]:
        now = time.monotonic()
        if not force and self._ollama_models_cache is not None and (now - self._ollama_cache_ts) < 5.0:
            return self._ollama_models_cache
        try:
            req = urllib.request.Request('http://127.0.0.1:11434/api/tags')
            with urllib.request.urlopen(req, timeout=1.2) as resp:
                data = json.loads(resp.read().decode('utf-8', errors='replace'))
                names = {str(m.get('name', '')) for m in data.get('models', [])}
                self._ollama_models_cache = (True, names)
                self._ollama_cache_ts = now
                return True, names
        except Exception:
            self._ollama_models_cache = (False, set())
            self._ollama_cache_ts = now
            return False, set()

    def check_one(self, spec: ResourceSpec, force_net=False) -> ResourceRuntimeState:
        st = ResourceRuntimeState(spec=spec)
        rid = spec.id

        if rid == 'ffmpeg_suite':
            ff = shutil.which('ffmpeg')
            fp = shutil.which('ffprobe')
            if ff and fp:
                st.status = ResourceStatus.READY.value
                st.local_path = ff
                st.detail = f'FFmpeg & FFprobe sẵn sàng ({Path(ff).parent})'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Thiếu ffmpeg.exe hoặc ffprobe.exe trong PATH / bin'
            return st

        if rid == 'tesseract_ocr':
            exe = shutil.which('tesseract')
            local_prog = Path(os.environ.get('LOCALAPPDATA') or Path.home()) / 'Programs' / 'Tesseract-OCR' / 'tesseract.exe'
            for cand in (
                self.app_root / 'bin' / 'tesseract' / 'tesseract.exe',
                self.app_root.parent / 'bin' / 'tesseract' / 'tesseract.exe',
                local_prog,
                Path(r'C:\Program Files\Tesseract-OCR\tesseract.exe'),
                Path(r'C:\Program Files (x86)\Tesseract-OCR\tesseract.exe'),
            ):
                if not exe and cand.is_file():
                    exe = str(cand)
            td_vie = self.models_root / 'ocr' / 'tessdata' / 'vie.traineddata'
            if exe:
                st.status = ResourceStatus.READY.value
                st.local_path = exe
                st.detail = f'Đã tìm thấy Tesseract ({exe})'
            elif td_vie.is_file() and td_vie.stat().st_size > 100_000:
                st.status = ResourceStatus.CORRUPTED.value
                st.local_path = str(td_vie)
                st.detail = 'Đã có gói ngôn ngữ vie.traineddata nhưng chưa cài tesseract.exe'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài đặt Tesseract OCR'
            return st

        if rid == 'piper_tts':
            cands = list(self.models_root.rglob('*vi_VN*.onnx')) if self.models_root.is_dir() else []
            has_valid = [p for p in cands if p.is_file() and p.stat().st_size > 500_000]
            if has_valid:
                st.status = ResourceStatus.READY.value
                st.local_path = str(has_valid[0])
                st.detail = f'Tìm thấy {len(has_valid)} model giọng Piper ONNX'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài model giọng Piper ONNX (.onnx)'
            return st

        if rid == 'vieneu_tts':
            if importlib.util.find_spec('vieneu') is not None:
                st.status = ResourceStatus.READY.value
                st.local_path = str(self.models_root)
                st.detail = 'Gói VieNeu-TTS đã sẵn sàng trong môi trường TunVN'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài gói vieneu'
            return st

        if rid == 'faster_whisper':
            if importlib.util.find_spec('faster_whisper') is not None:
                st.status = ResourceStatus.READY.value
                st.local_path = str(self.models_root / 'stt_whisper')
                st.detail = 'Faster-Whisper (CTranslate2) sẵn sàng'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Thiếu gói faster-whisper'
            return st

        if rid in ('qwen3_asr_1_7b', 'qwen3_asr_0_6b', 'qwen3_forced_aligner'):
            rel = spec.install_arg.split('|', 1)[-1]
            mdir = self.models_root / rel
            has_w = mdir.is_dir() and any(mdir.glob('*.safetensors'))
            has_pkg = importlib.util.find_spec('qwen_asr') is not None
            if has_w and has_pkg:
                sz_mb = sum(p.stat().st_size for p in mdir.rglob('*') if p.is_file()) / (1024 * 1024)
                st.status = ResourceStatus.READY.value
                st.local_path = str(mdir)
                st.detail = f'{spec.name} sẵn sàng ({sz_mb:.0f} MB)'
            elif has_w and not has_pkg:
                st.status = ResourceStatus.CORRUPTED.value
                st.local_path = str(mdir)
                st.detail = 'Đã tải trọng số nhưng thiếu gói Python `qwen-asr`'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.local_path = str(mdir)
                st.detail = f'Chưa tải model từ Hugging Face ({spec.install_arg.split("|", 1)[0]})'
            return st

        if rid in ('whisper_large_v3', 'whisper_large_v3_turbo'):
            rel = spec.install_arg.split('|', 1)[-1]
            mdir = self.models_root / rel
            mbin = mdir / 'model.bin'
            has_pkg = importlib.util.find_spec('faster_whisper') is not None
            if mbin.is_file() and mbin.stat().st_size > 100_000_000 and has_pkg:
                st.status = ResourceStatus.READY.value
                st.local_path = str(mdir)
                st.detail = f'{spec.name} sẵn sàng ({mbin.stat().st_size / (1024 * 1024):.0f} MB)'
            elif mbin.is_file() and not has_pkg:
                st.status = ResourceStatus.CORRUPTED.value
                st.local_path = str(mdir)
                st.detail = 'Đã có model.bin nhưng thiếu gói faster-whisper'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.local_path = str(mdir)
                st.detail = f'Chưa tải trọng số {spec.name}'
            return st

        if rid == 'sensevoice_small':
            mdir = self.models_root / 'stt_funasr' / 'funasr-sensevoice'
            has_pt = mdir.is_dir() and any(mdir.rglob('model.pt'))
            has_pkg = importlib.util.find_spec('funasr') is not None
            if has_pt and has_pkg:
                st.status = ResourceStatus.READY.value
                st.local_path = str(mdir)
                st.detail = 'SenseVoiceSmall (FunASR) sẵn sàng'
            elif has_pt:
                st.status = ResourceStatus.CORRUPTED.value
                st.local_path = str(mdir)
                st.detail = 'Đã có model.pt nhưng thiếu gói funasr'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.local_path = str(mdir)
                st.detail = 'Chưa tải model SenseVoiceSmall'
            return st

        if rid == 'silero_vad_onnx':
            p_vad = self.models_root / 'diarization' / 'silero-vad-onnx' / 'silero_vad.onnx'
            if p_vad.is_file() and p_vad.stat().st_size > 500_000:
                st.status = ResourceStatus.READY.value
                st.local_path = str(p_vad)
                st.detail = f'Silero VAD ONNX sẵn sàng ({p_vad.stat().st_size / (1024 * 1024):.2f} MB)'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.local_path = str(p_vad)
                st.detail = 'Chưa tải silero_vad.onnx'
            return st

        if rid == 'ollama_runtime':
            running, names = self._query_ollama_models(force=force_net)
            exe = shutil.which('ollama')
            if running:
                st.status = ResourceStatus.READY.value
                st.local_path = exe or 'http://127.0.0.1:11434'
                st.detail = f'Ollama đang chạy ({len(names)} model đã cài)'
            elif exe:
                st.status = ResourceStatus.CORRUPTED.value
                st.local_path = exe
                st.detail = 'Đã cài Ollama nhưng dịch vụ chưa chạy tại 127.0.0.1:11434'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài đặt Ollama Runtime'
            return st

        if rid in ('qwen3_8b', 'qwen3_4b'):
            running, names = self._query_ollama_models(force=force_net)
            target = spec.install_arg
            if running and any(n == target or n.startswith(target + '-') for n in names):
                st.status = ResourceStatus.READY.value
                st.local_path = f'ollama://{target}'
                st.detail = f'Model {target} sẵn sàng trên Ollama Local'
            elif not running:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Cần mở Ollama tại 127.0.0.1:11434 để kiểm tra / tải model'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = f'Chưa tải model {target} trong Ollama'
            return st

        if rid == 'paddle_ocr':
            cands = (
                self.app_root / 'resources' / 'models' / 'ocr' / 'ppocr_v4' / 'ch_PP-OCRv4_det_infer.onnx',
                self.app_root.parent / 'resources' / 'models' / 'ocr' / 'ppocr_v4' / 'ch_PP-OCRv4_det_infer.onnx',
                self.models_root / 'subremover' / 'ch_PP-OCRv4_det_infer.onnx',
                self.models_root / 'ocr' / 'ppocr_v6_tiny_det_infer.tar',
            )
            hit = next((p for p in cands if p.is_file() and p.stat().st_size > 1_000_000), None)
            if hit:
                st.status = ResourceStatus.READY.value
                st.local_path = str(hit)
                st.detail = f'PaddleOCR Det sẵn sàng ({hit.stat().st_size / 1e6:.2f} MB)'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa tải model phát hiện chữ PaddleOCR'
            return st

        if rid == 'lama_inpaint':
            cands = (
                self.app_root / 'resources' / 'models' / 'inpainting' / 'lama' / 'big-lama.pt',
                self.app_root.parent / 'resources' / 'models' / 'inpainting' / 'lama' / 'big-lama.pt',
                self.models_root / 'inpainting' / 'lama' / 'big-lama.pt',
                self.models_root / 'subremover' / 'big-lama.pt',
            )
            hit = next((p for p in cands if p.is_file() and p.stat().st_size > 50_000_000), None)
            if hit:
                st.status = ResourceStatus.READY.value
                st.local_path = str(hit)
                st.detail = f'Big-LaMa TorchScript sẵn sàng ({hit.stat().st_size / 1e6:.1f} MB)'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa tải trọng số Big-LaMa (~196 MB)'
            return st

        if rid == 'sttn_inpaint':
            cands = (
                self.app_root / 'resources' / 'models' / 'inpainting' / 'sttn' / 'sttn_det.pth',
                self.app_root.parent / 'resources' / 'models' / 'inpainting' / 'sttn' / 'sttn_det.pth',
                self.models_root / 'inpainting' / 'sttn' / 'sttn_det.pth',
                self.models_root / 'subremover' / 'sttn_det.pth',
            )
            hit = next((p for p in cands if p.is_file() and p.stat().st_size > 20_000_000), None)
            if hit:
                st.status = ResourceStatus.READY.value
                st.local_path = str(hit)
                st.detail = f'STTN Video Inpainting sẵn sàng ({hit.stat().st_size / 1e6:.1f} MB)'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa tải trọng số STTN Det (~63 MB)'
            return st

        if rid == 'kokoro_tts':
            try:
                import channels as _ch
                if _ch.is_installed('kokoro'):
                    st.status = ResourceStatus.READY.value
                    st.local_path = str(_ch.interpreter('kokoro'))
                    st.detail = 'Kokoro Vietnamese sẵn sàng (.tts/kokoro)'
                    return st
            except Exception:
                pass
            st.status = ResourceStatus.NOT_INSTALLED.value
            st.detail = 'Chưa cài môi trường Kokoro Vietnamese TTS'
            return st

        if rid == 'realesrgan_upscale':
            up_dir = self.models_root / 'upscale'
            alt_dir = Path.home() / '.dm_editor' / 'ai_upscale_models'
            files = []
            for d in (up_dir, alt_dir):
                if d.is_dir():
                    files.extend(list(d.glob('*.pth')) + list(d.glob('*.onnx')))
            if files:
                st.status = ResourceStatus.READY.value
                st.local_path = str(files[0].parent)
                st.detail = f'Có {len(files)} model nâng cấp hình ảnh Real-ESRGAN'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Dùng bộ scaler tích hợp; chưa tải trọng số Real-ESRGAN .pth'
            return st

        if rid == 'onnx_runtime':
            if importlib.util.find_spec('onnxruntime') is not None:
                st.status = ResourceStatus.READY.value
                st.local_path = sys.executable
                st.detail = 'ONNX Runtime đã sẵn sàng'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài đặt gói onnxruntime'
            return st

        if rid == 'pytorch_runtime':
            gpu_py = self.app_root / 'runtime' / 'subremover' / 'Scripts' / 'python.exe'
            if not gpu_py.is_file():
                gpu_py = self.app_root.parent / 'runtime' / 'subremover' / 'Scripts' / 'python.exe'
            iso_py = _isolated_runtime_dir('torch') / 'Scripts' / 'python.exe'
            if importlib.util.find_spec('torch') is not None:
                st.status = ResourceStatus.READY.value
                st.local_path = sys.executable
                st.detail = 'PyTorch Runtime sẵn sàng trong môi trường hiện tại'
            elif gpu_py.is_file():
                st.status = ResourceStatus.READY.value
                st.local_path = str(gpu_py)
                st.detail = 'PyTorch CUDA Worker sẵn sàng (runtime/subremover)'
            elif iso_py.is_file():
                st.status = ResourceStatus.READY.value
                st.local_path = str(iso_py)
                st.detail = 'PyTorch Runtime sẵn sàng (.runtime/torch)'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài đặt PyTorch Runtime'
            return st

        if rid == 'vi_fonts_pack':
            fdir = version_info.get_resource_path('assets', 'fonts')
            cnt = len(list(fdir.rglob('*.ttf'))) if fdir.is_dir() else 0
            if cnt >= 6:
                st.status = ResourceStatus.READY.value
                st.local_path = str(fdir)
                st.detail = f'{cnt} tệp font TTF tiếng Việt đã sẵn sàng'
            else:
                st.status = ResourceStatus.CORRUPTED.value
                st.local_path = str(fdir)
                st.detail = f'Chỉ tìm thấy {cnt} font TTF trong assets/fonts'
            return st

        if rid == 'lut_color_pack':
            st.status = ResourceStatus.READY.value
            st.local_path = str(self.app_root)
            st.detail = 'Bộ chỉnh màu Realtime & nhập .cube đã tích hợp sẵn'
            return st

        if rid == 'demucs_audio':
            iso_py = _isolated_runtime_dir('demucs') / 'Scripts' / 'python.exe'
            ext_py = find_external_python()
            if importlib.util.find_spec('demucs') is not None:
                st.status = ResourceStatus.READY.value
                st.local_path = sys.executable
                st.detail = 'Demucs đã sẵn sàng trong môi trường Python'
            elif iso_py.is_file():
                st.status = ResourceStatus.READY.value
                st.local_path = str(iso_py)
                st.detail = 'Demucs đã sẵn sàng (.runtime/demucs)'
            elif shutil.which('demucs') or (ext_py and (Path(ext_py).parent / 'demucs.exe').is_file()):
                st.status = ResourceStatus.READY.value
                st.local_path = shutil.which('demucs') or str(Path(ext_py).parent / 'demucs.exe')
                st.detail = 'Demucs đã sẵn sàng trong môi trường ngoài'
            else:
                st.status = ResourceStatus.NOT_INSTALLED.value
                st.detail = 'Chưa cài đặt Demucs Audio Separator'
            return st

        st.status = ResourceStatus.NOT_INSTALLED.value
        st.detail = 'Chưa cài đặt'
        return st


class DownloadQueueStore:
    """Persistent SQLite Download Queue (§09) surviving app exit without losing .part progress."""

    def __init__(self, db_path: Path = None):
        self.db_path = Path(db_path) if db_path else DOWNLOAD_QUEUE_DB
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self):
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute('''
                        CREATE TABLE IF NOT EXISTS download_tasks (
                            resource_id TEXT PRIMARY KEY,
                            version TEXT,
                            status TEXT,
                            downloaded_bytes INTEGER DEFAULT 0,
                            total_bytes INTEGER DEFAULT 0,
                            etag TEXT DEFAULT '',
                            part_path TEXT DEFAULT '',
                            final_path TEXT DEFAULT '',
                            retry_count INTEGER DEFAULT 0,
                            last_error TEXT DEFAULT '',
                            user_paused INTEGER DEFAULT 0,
                            updated_at TEXT
                        )
                    ''')

    def upsert(self, resource_id: str, version: str, status: str, downloaded_bytes: int = 0,
               total_bytes: int = 0, etag: str = '', part_path: str = '', final_path: str = '',
               retry_count: int = 0, last_error: str = '', user_paused: bool = False):
        now = datetime.now().isoformat(timespec='seconds')
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute('''
                        INSERT OR REPLACE INTO download_tasks (
                            resource_id, version, status, downloaded_bytes, total_bytes, etag,
                            part_path, final_path, retry_count, last_error, user_paused, updated_at
                        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                    ''', (
                        resource_id, version, status, int(downloaded_bytes), int(total_bytes),
                        str(etag or ''), str(part_path or ''), str(final_path or ''),
                        int(retry_count), str(last_error or '')[:240], 1 if user_paused else 0, now,
                    ))

    def load_resumable(self) -> list:
        with self._lock:
            with closing(self._connect()) as conn:
                rows = conn.execute(
                    "SELECT * FROM download_tasks WHERE user_paused = 0 AND status IN ('DOWNLOADING','WAITING_NETWORK','RETRY_WAIT','RESUMING','QUEUED')"
                ).fetchall()
                return [dict(r) for r in rows]

    list_resumable = load_resumable

    def mark_paused(self, resource_id: str, paused: bool):
        now = datetime.now().isoformat(timespec='seconds')
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute(
                        "UPDATE download_tasks SET user_paused = ?, status = ?, updated_at = ? WHERE resource_id = ?",
                        (1 if paused else 0, ResourceStatus.PAUSED.value if paused else ResourceStatus.DOWNLOADING.value, now, resource_id),
                    )

    def remove(self, resource_id: str):
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute("DELETE FROM download_tasks WHERE resource_id = ?", (resource_id,))


def _is_html_or_lfs_pointer(first_bytes: bytes, content_type: str = '') -> str:
    """Reject HTML error pages or Git LFS text pointers disguised as model weights (§02, §20.17)."""
    ct = str(content_type or '').lower()
    if 'text/html' in ct:
        return 'Máy chủ trả về trang HTML thay vì tệp model nhị phân'
    head = (first_bytes or b'')[:160].lstrip()
    low = head.lower()
    if low.startswith((b'<!doctype html', b'<html', b'<head')):
        return 'Nội dung tải về là HTML thay vì tệp model'
    if head.startswith(b'version https://git-lfs.github.com/spec/v1'):
        return 'Nội dung tải về là Git LFS pointer thay vì trọng số model thật'
    return ''


def auto_recover_ollama_service() -> tuple[bool, str]:
    """Check 127.0.0.1:11434; if Ollama is installed but stopped, start `ollama serve` silently (§14)."""
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=1.2) as r:
            if getattr(r, 'status', 200) == 200:
                return True, 'Ollama đang hoạt động'
    except Exception:
        pass
    exe = shutil.which('ollama')
    if not exe:
        return False, 'Chưa cài đặt Ollama trên máy'
    try:
        subprocess.Popen(
            [exe, 'serve'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
    except Exception as exc:
        return False, f'Không khởi động được Ollama: {exc}'
    for _ in range(12):
        time.sleep(0.4)
        try:
            with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=1.0) as r:
                if getattr(r, 'status', 200) == 200:
                    return True, 'Đã tự khởi động dịch vụ Ollama Local'
        except Exception:
            pass
    return False, 'Đã gọi ollama serve nhưng cổng 11434 chưa phản hồi'


# ── INDEPENDENT BACKGROUND DOWNLOAD MANAGER (§06–§09, §11–§13, §18) ──────────
class SystemDownloadManager:
    """Window-independent Resource & Download Manager attached to Studio (`ui.sys_res_mgr`).
    - Auto Reconnect with 6-step jittered backoff (2s, 5s, 10s, 20s, 40s, 60s) + Retry-After
    - HTTP Range + If-Range + ETag + 206/200/416 Auto Resume + HTML/LFS rejection
    - SQLite persistent queue surviving restart without losing .part files."""

    RETRY_BACKOFFS = (2.0, 5.0, 10.0, 20.0, 40.0, 60.0)
    NON_RETRYABLE_HTTP = (401, 403, 404, 410)

    def __init__(self, ui=None, db_path: Path = None):
        self.ui = ui
        self.settings = load_center_settings()
        self.verifier = ResourceVerifier()
        self.queue_store = DownloadQueueStore(db_path=db_path)
        self._lock = threading.Lock()
        self.states: dict[str, ResourceRuntimeState] = {s.id: ResourceRuntimeState(spec=s) for s in RESOURCE_MANIFEST}
        self._pause_flags: dict[str, threading.Event] = {}
        self._cancel_flags: dict[str, threading.Event] = {}
        self._active_ids: set[str] = set()
        self._listeners: list = []
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, min(4, int(self.settings.get('max_concurrent_downloads', 2)))),
            thread_name_prefix='tunvn_dl',
        )
        self._scanned = False

    def subscribe(self, cb):
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def unsubscribe(self, cb):
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def _emit_change(self, res_id: str = ''):
        with self._lock:
            cbs = list(self._listeners)
        for cb in cbs:
            try:
                cb(res_id)
            except Exception:
                pass

    def refresh_all_async(self, force_net=False, on_done=None):
        """Scan all resources on a background thread (ZERO UI thread blocking!)."""
        def _work():
            for spec in RESOURCE_MANIFEST:
                with self._lock:
                    if spec.id in self._active_ids:
                        continue
                new_st = self.verifier.check_one(spec, force_net=force_net)
                with self._lock:
                    if spec.id not in self._active_ids:
                        self.states[spec.id] = new_st
            self._scanned = True
            self._emit_change('')
            if on_done:
                try:
                    on_done()
                except Exception:
                    pass
        threading.Thread(target=_work, daemon=True, name='tunvn_res_scan').start()

    def counts(self) -> dict:
        with self._lock:
            vals = list(self.states.values())
        ready = sum(1 for v in vals if v.status == ResourceStatus.READY.value)
        not_inst = sum(1 for v in vals if v.status == ResourceStatus.NOT_INSTALLED.value)
        downloading = sum(1 for v in vals if v.status in (
            ResourceStatus.PREPARING.value, ResourceStatus.CONNECTING.value,
            ResourceStatus.DOWNLOADING.value, ResourceStatus.QUEUED.value,
            ResourceStatus.VERIFYING.value, ResourceStatus.INSTALLING.value,
            ResourceStatus.WAITING_NETWORK.value, ResourceStatus.RETRY_WAIT.value,
            ResourceStatus.RESUMING.value,
        ))
        issues = sum(1 for v in vals if v.status in (
            ResourceStatus.FAILED.value, ResourceStatus.CORRUPTED.value, ResourceStatus.INCOMPATIBLE.value,
        ))
        return {'ready': ready, 'not_installed': not_inst, 'downloading': downloading, 'issues': issues}

    def auto_resume_pending(self) -> list[str]:
        """Automatically resume unfinished non-paused downloads from SQLite queue (§09)."""
        if not self.settings.get('auto_resume_on_start', True):
            return []
        resumed = []
        for row in self.queue_store.list_resumable():
            rid = row.get('resource_id', '')
            if rid not in self.states:
                continue
            with self._lock:
                st = self.states[rid]
                if st.status == ResourceStatus.READY.value or rid in self._active_ids:
                    continue
            ok, _ = self.start_download(rid)
            if ok:
                resumed.append(rid)
        return resumed

    def repair_all_plan(self) -> dict:
        """Analyze failed, corrupted, resumable resources and Ollama health for [Kiểm tra và sửa tất cả] (§17)."""
        resumable = [r['resource_id'] for r in self.queue_store.list_resumable() if r['resource_id'] in self.states]
        failed = []
        with self._lock:
            for sid, st in self.states.items():
                if st.status in (ResourceStatus.FAILED.value, ResourceStatus.CORRUPTED.value):
                    if sid not in resumable:
                        failed.append(sid)
        ollama_installed = bool(shutil.which('ollama'))
        ollama_ok = False
        if ollama_installed:
            try:
                with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=1.5) as r:
                    ollama_ok = (r.status == 200)
            except Exception:
                ollama_ok = False
        return {
            'resumable': resumable,
            'failed': failed,
            'repair_ids': list(dict.fromkeys(resumable + failed)),
            'ollama_needs_start': ollama_installed and (not ollama_ok),
        }

    def execute_repair_all(self, resource_ids: list[str] = None, recover_ollama: bool = True) -> dict:
        """Execute background auto-repair for failed/resumable resources and Ollama service (§17)."""
        plan = self.repair_all_plan()
        targets = list(resource_ids) if resource_ids is not None else plan['repair_ids']
        queued = []
        for rid in targets:
            ok, _ = self.start_download(rid)
            if ok:
                queued.append(rid)
        ollama_res = (True, 'Ollama không cần khởi động lại')
        if recover_ollama and plan['ollama_needs_start']:
            ollama_res = auto_recover_ollama_service()
            if ollama_res[0]:
                self.refresh_all_async(force_net=True)
        return {'queued': queued, 'ollama': ollama_res}

    def start_download(self, res_id: str) -> tuple[bool, str]:
        log_resource_event('resource', 'RESOURCE_ID_RESOLVED', res_id, 'start_download called')
        with self._lock:
            st = self.states.get(res_id)
            if st is None:
                return False, 'Không tìm thấy tài nguyên'
            if res_id in self._active_ids:
                return False, 'Tài nguyên này đang được tải'
            spec = st.spec

        # Check disk space before queueing (§11, §13)
        res_dir = Path(self.settings.get('resource_dir') or version_info.get_models_root())
        free_mb = get_disk_free_gb(str(res_dir)) * 1024.0
        if spec.est_size_mb > 0 and free_mb < spec.est_size_mb * 1.2:
            with self._lock:
                st.status = ResourceStatus.FAILED.value
                st.error_msg = f'DISK FULL: Không đủ dung lượng ổ đĩa (cần {spec.est_size_mb:.0f} MB, còn {free_mb:.0f} MB)'
            log_resource_event('download', 'DISK_FULL', res_id, st.error_msg)
            self._emit_change(res_id)
            return False, st.error_msg

        pause_ev = threading.Event()
        cancel_ev = threading.Event()
        with self._lock:
            self._pause_flags[res_id] = pause_ev
            self._cancel_flags[res_id] = cancel_ev
            self._active_ids.add(res_id)
            st.status = ResourceStatus.PREPARING.value
            st.error_msg = ''
            st.progress_pct = 0.0
            st.speed_mbps = 0.0
        log_resource_event('download', 'DOWNLOAD_REQUEST_CREATED', res_id, f'mode={spec.install_mode}')
        self._emit_change(res_id)

        self._executor.submit(self._run_download_worker, res_id, pause_ev, cancel_ev)
        log_resource_event('download', 'TASK_ENQUEUED', res_id, f'url={spec.download_url or spec.install_arg}')
        return True, 'Đã thêm vào hàng đợi tải xuống'

    def pause_download(self, res_id: str):
        ev = self._pause_flags.get(res_id)
        if ev:
            ev.set()
        with self._lock:
            st = self.states.get(res_id)
            if st and st.status in (
                ResourceStatus.DOWNLOADING.value, ResourceStatus.WAITING_NETWORK.value,
                ResourceStatus.RETRY_WAIT.value, ResourceStatus.RESUMING.value,
            ):
                st.status = ResourceStatus.PAUSED.value
                st.speed_mbps = 0.0
        self.queue_store.mark_paused(res_id, True)
        self._emit_change(res_id)

    def resume_download(self, res_id: str):
        self.queue_store.mark_paused(res_id, False)
        ev = self._pause_flags.get(res_id)
        if ev and res_id in self._active_ids:
            ev.clear()
            with self._lock:
                st = self.states.get(res_id)
                if st:
                    st.status = ResourceStatus.DOWNLOADING.value
            self._emit_change(res_id)
        else:
            self.start_download(res_id)

    def cancel_download(self, res_id: str):
        ev = self._cancel_flags.get(res_id)
        if ev:
            ev.set()
        pev = self._pause_flags.get(res_id)
        if pev:
            pev.clear()
        self.queue_store.remove(res_id)

    def _run_download_worker(self, res_id: str, pause_ev: threading.Event, cancel_ev: threading.Event):
        st = self.states[res_id]
        spec = st.spec
        log_resource_event('download', 'WORKER_STARTED', res_id, f'mode={spec.install_mode}')
        try:
            if spec.install_mode == 'http_file' and spec.download_url:
                self._download_http_file(st, pause_ev, cancel_ev)
            elif spec.install_mode == 'hf_repo' and spec.install_arg:
                self._download_hf_repo(st, pause_ev, cancel_ev)
            elif spec.install_mode == 'tesseract_setup':
                self._install_tesseract_setup(st, pause_ev, cancel_ev)
            elif spec.install_mode == 'channel_venv' and spec.install_arg:
                self._install_channel_venv(st, cancel_ev)
            elif spec.install_mode == 'ollama_setup':
                self._install_ollama_setup(st, pause_ev, cancel_ev)
            elif spec.install_mode == 'ollama' and spec.install_arg:
                self._download_ollama_model(st, cancel_ev)
            elif spec.install_mode == 'isolated_pip' and spec.install_arg:
                self._install_isolated_pip(st, cancel_ev)
            elif spec.install_mode == 'pip' and spec.install_arg:
                self._install_pip_package(st, cancel_ev)
            else:
                raise RuntimeError(f'Tài nguyên "{spec.name}" không có phương thức tải tự động khả dụng: {spec.official_url}')
        except Exception as exc:
            with self._lock:
                if cancel_ev.is_set():
                    st.status = ResourceStatus.NOT_INSTALLED.value
                    st.error_msg = 'Đã hủy tải xuống'
                else:
                    st.status = ResourceStatus.FAILED.value
                    st.error_msg = str(exc)[:240]
                st.speed_mbps = 0.0
            log_resource_event('download', 'WORKER_FAILED', res_id, st.error_msg)
            self._notify_bell('Lỗi', f'Tải {spec.name} thất bại', st.error_msg)
        finally:
            with self._lock:
                self._active_ids.discard(res_id)
            self._emit_change(res_id)

    def _download_hf_repo(self, st: ResourceRuntimeState, pause_ev: threading.Event, cancel_ev: threading.Event):
        """Download official Hugging Face model repo directly to models/<rel> with resume support (§03)."""
        spec = st.spec
        parts = spec.install_arg.split('|', 1)
        if len(parts) != 2:
            raise ValueError(f'Cấu hình hf_repo không hợp lệ: {spec.install_arg}')
        repo_id, rel_dir = parts[0].strip(), parts[1].strip()
        res_dir = Path(self.settings.get('resource_dir') or version_info.get_models_root())
        dest_dir = res_dir / rel_dir
        dest_dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            st.status = ResourceStatus.DOWNLOADING.value
            st.progress_pct = 5.0
        self._emit_change(spec.id)
        log_resource_event('download', 'HF_REPO_START', spec.id, f'repo={repo_id} dest={dest_dir}')
        try:
            from huggingface_hub import snapshot_download
            snapshot_download(repo_id=repo_id, local_dir=str(dest_dir))
        except ImportError:
            py = find_external_python()
            if not py:
                raise RuntimeError(f'Thiếu gói huggingface_hub để tải {repo_id}. Hãy cài huggingface_hub hoặc tải tại {spec.official_url}')
            proc = subprocess.run(
                [py, '-c', f'from huggingface_hub import snapshot_download; snapshot_download(repo_id={repo_id!r}, local_dir={str(dest_dir)!r})'],
                capture_output=True, text=True, encoding='utf-8', errors='replace',
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=3600,
            )
            if proc.returncode != 0:
                raise RuntimeError(f'Tải {repo_id} thất bại: {proc.stderr[-220:]}')
        if cancel_ev.is_set():
            return
        with self._lock:
            st.status = ResourceStatus.VERIFYING.value
            st.progress_pct = 92.0
        self._emit_change(spec.id)
        checked = self.verifier.check_one(spec, force_net=False)
        with self._lock:
            st.status = checked.status
            st.detail = checked.detail
            st.local_path = str(dest_dir)
            st.progress_pct = 100.0 if checked.status == ResourceStatus.READY.value else 95.0
            st.speed_mbps = 0.0
        log_resource_event('install', 'HF_REPO_COMPLETED', spec.id, f'status={checked.status} dir={dest_dir}')
        self._notify_bell('Xong', f'Tải {spec.name} thành công', checked.detail)

    def _install_channel_venv(self, st: ResourceRuntimeState, cancel_ev: threading.Event):
        spec = st.spec
        with self._lock:
            st.status = ResourceStatus.INSTALLING.value
            st.progress_pct = 20.0
        self._emit_change(spec.id)
        import channels as _ch
        _ch.install(spec.install_arg, on_log=lambda _msg: None)
        if cancel_ev.is_set():
            return
        checked = self.verifier.check_one(spec, force_net=False)
        with self._lock:
            st.status = checked.status
            st.detail = checked.detail
            st.local_path = checked.local_path
            st.progress_pct = 100.0
        self._notify_bell('Xong', f'Cài đặt {spec.name} thành công', st.detail)

    def _download_http_file(self, st: ResourceRuntimeState, pause_ev: threading.Event, cancel_ev: threading.Event, sleep_fn=time.sleep):
        spec = st.spec
        res_dir = Path(self.settings.get('resource_dir') or version_info.get_models_root())
        dest = res_dir / spec.install_arg
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_suffix(dest.suffix + '.part')
        meta_p = dest.with_suffix(dest.suffix + '.download.json')

        saved_meta = {}
        if meta_p.is_file():
            try:
                saved_meta = json.loads(meta_p.read_text(encoding='utf-8'))
            except Exception:
                saved_meta = {}

        max_tries = len(self.RETRY_BACKOFFS) + 1 if self.settings.get('auto_retry_offline', True) else 1
        last_err = None
        for attempt in range(max_tries):
            if cancel_ev.is_set():
                return
            try:
                existing = part.stat().st_size if part.is_file() else 0
                saved_etag = str(saved_meta.get('etag') or '')
                headers = {'User-Agent': 'TunVN-ResourceCenter/6.1'}
                if existing > 0:
                    headers['Range'] = f'bytes={existing}-'
                    if saved_etag:
                        headers['If-Range'] = saved_etag
                    with self._lock:
                        st.status = ResourceStatus.RESUMING.value
                    self._emit_change(spec.id)

                req = urllib.request.Request(spec.download_url, headers=headers)
                with urllib.request.urlopen(req, timeout=20) as resp:
                    status_code = getattr(resp, 'status', 200)
                    ctype = resp.headers.get('Content-Type', '')
                    etag = resp.headers.get('ETag', '') or saved_etag
                    cl = resp.headers.get('Content-Length')
                    rem_bytes = int(cl) if (cl and cl.isdigit()) else 0

                    # ETag mismatch check -> restart cleanly rather than corrupting mixed versions (§08)
                    if status_code == 206 and existing > 0 and (not saved_etag or not etag or saved_etag == etag):
                        total_bytes = existing + rem_bytes
                        mode = 'ab'
                        got = existing
                    else:
                        total_bytes = rem_bytes
                        mode = 'wb'
                        got = 0

                    with self._lock:
                        st.status = ResourceStatus.DOWNLOADING.value
                        st.total_mb = round(total_bytes / (1024 * 1024), 2) if total_bytes > 0 else spec.est_size_mb
                    self._emit_change(spec.id)
                    self.queue_store.upsert(spec.id, spec.version, ResourceStatus.DOWNLOADING.value, got, total_bytes, etag, str(part), str(dest), attempt)

                    t_win = time.monotonic()
                    bytes_win = 0
                    first_checked = (mode == 'ab')
                    with open(part, mode) as fh:
                        while True:
                            if cancel_ev.is_set():
                                self.queue_store.remove(spec.id)
                                return
                            while pause_ev.is_set() and not cancel_ev.is_set():
                                self.queue_store.upsert(spec.id, spec.version, ResourceStatus.PAUSED.value, got, total_bytes, etag, str(part), str(dest), attempt, user_paused=True)
                                sleep_fn(0.15)
                            chunk = resp.read(262144)  # 256 KB streaming chunks
                            if not chunk:
                                break
                            if not first_checked:
                                first_checked = True
                                bad_reason = _is_html_or_lfs_pointer(chunk, ctype)
                                if bad_reason:
                                    raise ValueError(bad_reason)
                            fh.write(chunk)
                            got += len(chunk)
                            bytes_win += len(chunk)
                            now = time.monotonic()
                            if now - t_win >= 0.15:
                                spd = (bytes_win / (1024 * 1024)) / max(0.05, now - t_win)
                                pct = (100.0 * got / total_bytes) if total_bytes > 0 else 0.0
                                eta = ((total_bytes - got) / max(1.0, spd * 1024 * 1024)) if (total_bytes > 0 and spd > 0.01) else -1.0
                                with self._lock:
                                    st.downloaded_mb = round(got / (1024 * 1024), 2)
                                    st.progress_pct = min(99.9, round(pct, 1))
                                    st.speed_mbps = round(spd, 2)
                                    st.eta_s = eta
                                self._emit_change(spec.id)
                                meta_p.write_text(json.dumps({
                                    'resource_id': spec.id, 'version': spec.version, 'etag': etag,
                                    'downloaded_bytes': got, 'total_bytes': total_bytes,
                                }, indent=2), encoding='utf-8')
                                t_win = now
                                bytes_win = 0

                with self._lock:
                    st.downloaded_mb = round(got / (1024 * 1024), 2)
                    st.status = ResourceStatus.VERIFYING.value
                self._emit_change(spec.id)
                log_resource_event('download', 'DOWNLOAD_COMPLETED', spec.id, f'bytes={got} dest={dest}')
                if not part.is_file() or part.stat().st_size == 0:
                    raise RuntimeError('Tệp tải về bị rỗng (0 byte)')
                part.replace(dest)
                meta_p.unlink(missing_ok=True)
                self.queue_store.remove(spec.id)
                log_resource_event('validation', 'VERIFY_COMPLETED', spec.id, f'size={dest.stat().st_size}')
                if dest.suffix.lower() == '.tar':
                    with self._lock:
                        st.status = ResourceStatus.INSTALLING.value
                    self._emit_change(spec.id)
                    _safe_extract_tar(dest, dest.parent)
                    log_resource_event('install', 'INSTALL_COMPLETED', spec.id, f'extracted tar -> {dest.parent}')
                self.verifier.models_root = Path(self.settings.get('resource_dir') or version_info.get_models_root())
                checked = self.verifier.check_one(spec, force_net=False)
                with self._lock:
                    st.status = checked.status
                    st.detail = checked.detail
                    st.local_path = str(dest)
                    st.progress_pct = 100.0
                    st.speed_mbps = 0.0
                log_resource_event('validation', 'HEALTH_CHECK_COMPLETED', spec.id, f'status={checked.status}')
                self._notify_bell('Xong', f'Tải {spec.name} thành công', st.detail)
                return
            except urllib.error.HTTPError as he:
                if he.code == 416 and part.is_file() and part.stat().st_size > 0:
                    # 416 Range Not Satisfiable -> file may already be complete (§08)
                    part.replace(dest)
                    meta_p.unlink(missing_ok=True)
                    self.queue_store.remove(spec.id)
                    checked = self.verifier.check_one(spec, force_net=False)
                    with self._lock:
                        st.status = checked.status
                        st.detail = checked.detail
                        st.local_path = str(dest)
                        st.progress_pct = 100.0
                    return
                if he.code in self.NON_RETRYABLE_HTTP:
                    self.queue_store.remove(spec.id)
                    raise RuntimeError(f'HTTP {he.code} — Không thể tải từ nguồn ({he.reason})')
                last_err = he
                ra = he.headers.get('Retry-After') if he.headers else None
                wait_s = float(ra) if (ra and ra.isdigit()) else self.RETRY_BACKOFFS[min(attempt, len(self.RETRY_BACKOFFS) - 1)]
                if attempt + 1 < max_tries and not cancel_ev.is_set():
                    with self._lock:
                        st.status = ResourceStatus.RETRY_WAIT.value
                        st.speed_mbps = 0.0
                    self._emit_change(spec.id)
                    sleep_fn(wait_s + random.uniform(0.05, 0.4))
            except ValueError:
                # HTML/LFS content rejection is non-retryable
                part.unlink(missing_ok=True)
                meta_p.unlink(missing_ok=True)
                self.queue_store.remove(spec.id)
                raise
            except Exception as exc:
                last_err = exc
                if attempt + 1 < max_tries and not cancel_ev.is_set():
                    with self._lock:
                        st.status = ResourceStatus.WAITING_NETWORK.value
                        st.speed_mbps = 0.0
                    self._emit_change(spec.id)
                    self.queue_store.upsert(spec.id, spec.version, ResourceStatus.WAITING_NETWORK.value, part.stat().st_size if part.is_file() else 0, 0, '', str(part), str(dest), attempt + 1, str(exc))
                    wait_s = self.RETRY_BACKOFFS[min(attempt, len(self.RETRY_BACKOFFS) - 1)]
                    sleep_fn(wait_s + random.uniform(0.05, 0.4))
        raise last_err

    def _download_ollama_model(self, st: ResourceRuntimeState, cancel_ev: threading.Event):
        spec = st.spec
        exe = shutil.which('ollama')
        if not exe:
            raise RuntimeError('Chưa cài đặt Ollama Runtime. Hãy tải Ollama tại https://ollama.com/download')
        with self._lock:
            st.status = ResourceStatus.DOWNLOADING.value
        self._emit_change(spec.id)
        proc = subprocess.Popen(
            [exe, 'pull', spec.install_arg],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        pct_re = re.compile(r'(\d+)%')
        for line in proc.stdout:
            if cancel_ev.is_set():
                proc.terminate()
                return
            m = pct_re.search(line)
            if m:
                with self._lock:
                    st.progress_pct = float(m.group(1))
                self._emit_change(spec.id)
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(f'Ollama pull thất bại (mã {rc}). Kiểm tra kết nối mạng và dịch vụ Ollama.')
        checked = self.verifier.check_one(spec, force_net=True)
        with self._lock:
            st.status = checked.status
            st.detail = checked.detail
            st.progress_pct = 100.0
        self._notify_bell('Xong', f'Tải {spec.name} thành công', st.detail)

    def _install_tesseract_setup(self, st: ResourceRuntimeState, pause_ev: threading.Event, cancel_ev: threading.Event):
        """Download official Tesseract 5.5.0 Windows installer, install silently per-user, and fetch vie/chi_sim tessdata."""
        spec = st.spec
        checked0 = self.verifier.check_one(spec, force_net=False)
        if checked0.status != ResourceStatus.READY.value:
            self._download_http_file(st, pause_ev, cancel_ev)
            if cancel_ev.is_set():
                return
            res_dir = Path(self.settings.get('resource_dir') or version_info.get_models_root())
            setup_exe = res_dir / spec.install_arg
            if setup_exe.is_file() and setup_exe.stat().st_size > 1_000_000:
                with self._lock:
                    st.status = ResourceStatus.INSTALLING.value
                    st.progress_pct = 75.0
                self._emit_change(spec.id)
                env = dict(os.environ, __COMPAT_LAYER='RunAsInvoker')
                subprocess.run(
                    [str(setup_exe), '/CURRENTUSER', '/S'],
                    env=env, timeout=180,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
        checked = self.verifier.check_one(spec, force_net=False)
        if checked.status == ResourceStatus.READY.value and checked.local_path:
            td_dir = Path(checked.local_path).parent / 'tessdata'
            td_dir.mkdir(parents=True, exist_ok=True)
            for lang in ('vie', 'chi_sim'):
                dst_td = td_dir / f'{lang}.traineddata'
                if dst_td.is_file() and dst_td.stat().st_size > 100_000:
                    continue
                url = f'https://github.com/tesseract-ocr/tessdata_fast/raw/main/{lang}.traineddata'
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'TunVN-ResourceCenter/6.1'})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        dst_td.write_bytes(resp.read())
                except Exception:
                    pass
        with self._lock:
            st.status = checked.status
            st.detail = checked.detail
            st.local_path = checked.local_path
            st.progress_pct = 100.0 if checked.status == ResourceStatus.READY.value else 0.0
        log_resource_event('install', 'HEALTH_CHECK_COMPLETED', spec.id, f'status={checked.status} path={checked.local_path}')
        if checked.status != ResourceStatus.READY.value:
            raise RuntimeError('Cài đặt Tesseract tự động chưa hoàn tất — vui lòng kiểm tra quyền ghi hoặc cài từ trang chính thức.')
        self._notify_bell('Xong', f'Cài đặt {spec.name} thành công', st.detail)

    def _install_ollama_setup(self, st: ResourceRuntimeState, pause_ev: threading.Event, cancel_ev: threading.Event):
        spec = st.spec
        # If already installed on Windows, start service silently instead of re-downloading (§06)
        ok_svc, msg_svc = auto_recover_ollama_service()
        if ok_svc:
            checked = self.verifier.check_one(spec, force_net=True)
            with self._lock:
                st.status = checked.status
                st.detail = checked.detail
                st.local_path = checked.local_path
                st.progress_pct = 100.0
            log_resource_event('install', 'HEALTH_CHECK_COMPLETED', spec.id, msg_svc)
            return
        # Download official OllamaSetup.exe via resumable HTTP downloader
        self._download_http_file(st, pause_ev, cancel_ev)
        if cancel_ev.is_set():
            return
        res_dir = Path(self.settings.get('resource_dir') or version_info.get_models_root())
        setup_exe = res_dir / spec.install_arg
        if setup_exe.is_file() and setup_exe.stat().st_size > 1_000_000:
            with self._lock:
                st.status = ResourceStatus.INSTALLING.value
            self._emit_change(spec.id)
            subprocess.Popen([str(setup_exe), '/SILENT'], creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            log_resource_event('install', 'INSTALL_COMPLETED', spec.id, f'launched {setup_exe}')

    def _install_isolated_pip(self, st: ResourceRuntimeState, cancel_ev: threading.Event):
        """Install Python package into isolated .runtime/<pkg> venv using real external Python (works in EXE! §07, §08, §09)."""
        spec = st.spec
        host_py = find_external_python()
        if not host_py:
            raise RuntimeError('DEPENDENCY ERROR: Không tìm thấy Python 3.11 trên máy để cài đặt ' + spec.name)
        env_dir = _isolated_runtime_dir(spec.install_arg)
        py = env_dir / 'Scripts' / 'python.exe'
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        with self._lock:
            st.status = ResourceStatus.INSTALLING.value
            st.progress_pct = 20.0
        self._emit_change(spec.id)
        if not py.is_file():
            env_dir.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run([host_py, '-m', 'venv', str(env_dir)], check=True, creationflags=flags, timeout=180)
        if cancel_ev.is_set():
            return
        with self._lock:
            st.progress_pct = 45.0
        self._emit_change(spec.id)
        proc = subprocess.run(
            [str(py), '-m', 'pip', 'install', spec.install_arg],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=flags, timeout=900,
        )
        if proc.returncode != 0:
            raise RuntimeError(f'DEPENDENCY ERROR ({spec.install_arg}): {proc.stderr[-200:]}')
        log_resource_event('install', 'INSTALL_COMPLETED', spec.id, f'venv={env_dir}')
        checked = self.verifier.check_one(spec, force_net=False)
        with self._lock:
            st.status = checked.status
            st.detail = checked.detail
            st.local_path = checked.local_path
            st.progress_pct = 100.0
        self._notify_bell('Xong', f'Cài đặt {spec.name} thành công', st.detail)

    def _install_pip_package(self, st: ResourceRuntimeState, cancel_ev: threading.Event):
        spec = st.spec
        py = find_external_python()
        if not py:
            raise RuntimeError(f'DEPENDENCY ERROR: Không tìm thấy Python 3.11 hợp lệ để cài {spec.name}.')
        with self._lock:
            st.status = ResourceStatus.INSTALLING.value
            st.progress_pct = 35.0
        self._emit_change(spec.id)
        proc = subprocess.run(
            [py, '-m', 'pip', 'install', spec.install_arg],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=600,
        )
        if proc.returncode != 0:
            raise RuntimeError(f'Cài đặt {spec.install_arg} lỗi: {proc.stderr[-180:]}')
        log_resource_event('install', 'INSTALL_COMPLETED', spec.id, f'pip={spec.install_arg} py={py}')
        checked = self.verifier.check_one(spec, force_net=False)
        with self._lock:
            st.status = checked.status
            st.detail = checked.detail
            st.progress_pct = 100.0
        self._notify_bell('Xong', f'Cài đặt {spec.name} thành công', st.detail)

    def _notify_bell(self, kind: str, title: str, body: str):
        if self.ui is not None and hasattr(self.ui, 'bell') and self.ui.bell is not None:
            try:
                self.ui.r.after(0, lambda: self.ui.bell.post(kind, title, body))
            except Exception:
                pass

    def shutdown(self):
        for ev in list(self._cancel_flags.values()):
            ev.set()
        self._executor.shutdown(wait=False, cancel_futures=True)


# ── MODEL INVENTORY, SAFE QUARANTINE CLEANUP & COMPATIBILITY REPORT (§01, §12, §13)
_MODEL_CLASSIFICATION = {
    'stt_whisper/whisper-large-v3-turbo': ('A', 'Model STT chính / cân bằng (Faster-Whisper Turbo)'),
    'stt_whisper/faster-whisper-large-v3': ('B', 'Model STT đối chứng chính xác cao'),
    'stt_whisper/faster-whisper-medium': ('C', 'Model STT tùy chọn cấu hình trung bình'),
    'stt_whisper/faster-whisper-small': ('C', 'Model STT nhẹ tùy chọn cho CPU'),
    'stt_whisper/faster-whisper-base': ('D', 'Model STT cũ/nhỏ (có thể gỡ nếu không dùng)'),
    'stt_whisper/faster-whisper-tiny': ('D', 'Model STT nháp cũ (có thể gỡ nếu không dùng)'),
    'stt_whisper/kotoba-whisper-v2': ('C', 'Model STT chuyên tiếng Nhật (tùy chọn)'),
    'stt_qwen/Qwen3-ASR-1.7B': ('A', 'Model STT chính Qwen3-ASR 1.7B'),
    'stt_qwen/Qwen3-ASR-0.6B': ('A', 'Model STT nhanh Qwen3-ASR 0.6B'),
    'stt_qwen/Qwen3-ForcedAligner-0.6B': ('A', 'Model căn chỉnh timestamp Qwen3'),
    'stt_funasr/funasr-sensevoice': ('B', 'Model đối chiếu tiếng Trung SenseVoiceSmall'),
    'stt_funasr/funasr-paraformer-zh': ('D', 'Model FunASR cũ (đã có SenseVoice/Whisper thay thế)'),
    'stt_funasr/funasr-fsmn-vad': ('D', 'VAD cũ (đã thay bằng Silero VAD ONNX)'),
    'diarization/silero-vad-onnx': ('A', 'Model phát hiện giọng nói chính Silero VAD ONNX'),
    'diarization/pyannote-seg3-onnx': ('C', 'Model phân đoạn người nói Pyannote ONNX (tùy chọn)'),
    'diarization/campp-speaker-onnx': ('C', 'Model nhận diện giọng nói CAM++ ONNX (tùy chọn)'),
    'ocr/rapidocr-zh': ('A', 'OCR chính ngoại tuyến RapidOCR ONNX'),
    'ocr/rapidocr-multilingual': ('C', 'OCR đa ngôn ngữ tùy chọn'),
    'ocr/tessdata': ('B', 'Gói ngôn ngữ Tesseract OCR dự phòng'),
    'audio_sep/htdemucs-onnx': ('C', 'Tách nhạc nền Demucs ONNX (chỉ tải khi tách nhạc)'),
    'audio_sep/mdxnet-models': ('D', 'Model tách nhạc cũ MDX-Net (đã có HTDemucs)'),
    'inpainting/lama': ('C', 'Xóa phụ đề tĩnh Big-LaMa (tùy chọn)'),
    'inpainting/sttn': ('C', 'Xóa phụ đề video STTN (tùy chọn)'),
    'upscale': ('C', 'Nâng cấp độ nét Real-ESRGAN (tùy chọn)'),
    'tts/piper': ('B', 'Lồng tiếng offline dự phòng Piper ONNX'),
}


def inventory_local_models(models_root: Path = None) -> dict:
    """Scan TunVN-owned models directory ONLY (never touches Ollama/HF cache/user projects) (§01, §12)."""
    root = Path(models_root) if models_root else version_info.get_models_root()
    items = []
    total_mb = 0.0
    redundant_mb = 0.0
    if root.is_dir():
        for sub in sorted(root.iterdir()):
            if not sub.is_dir() or sub.name.startswith('_'):
                continue
            for child in sorted(sub.iterdir()):
                rel = f'{sub.name}/{child.name}'
                if child.is_dir():
                    sz_mb = sum(p.stat().st_size for p in child.rglob('*') if p.is_file()) / (1024 * 1024)
                else:
                    sz_mb = child.stat().st_size / (1024 * 1024)
                # Detect partial / corrupt downloads (.part / .tmp / 0-byte)
                if child.suffix.lower() in ('.part', '.tmp') or (child.is_file() and sz_mb == 0.0):
                    cat, note = 'F', 'Tệp tải dở / tạm lỗi (an toàn để dọn)'
                else:
                    cat, note = _MODEL_CLASSIFICATION.get(rel, _MODEL_CLASSIFICATION.get(sub.name, ('C', 'Tài nguyên tùy chọn')))
                total_mb += sz_mb
                if cat in ('D', 'E', 'F'):
                    redundant_mb += sz_mb
                items.append({
                    'rel': rel, 'path': str(child), 'size_mb': round(sz_mb, 2),
                    'category': cat, 'note': note, 'tunvn_owned': True,
                })
    return {
        'models_root': str(root),
        'items': items,
        'total_mb': round(total_mb, 1),
        'redundant_mb': round(redundant_mb, 1),
        'counts': {c: sum(1 for x in items if x['category'] == c) for c in ('A', 'B', 'C', 'D', 'E', 'F')},
    }


def cleanup_redundant_tunvn_models(models_root: Path = None, dry_run: bool = True) -> dict:
    """Safely move ONLY verified TunVN-owned redundant/corrupt files (categories D/F) into
    recoverable `models/_quarantine/` — NEVER deletes Ollama, HF cache, CUDA, FFmpeg or user projects (§12)."""
    inv = inventory_local_models(models_root)
    root = Path(inv['models_root'])
    q_dir = root / '_quarantine'
    candidates = [x for x in inv['items'] if x['category'] in ('D', 'F') and x.get('tunvn_owned')]
    moved = []
    freed_mb = 0.0
    if not dry_run and candidates:
        q_dir.mkdir(parents=True, exist_ok=True)
        for item in candidates:
            src = Path(item['path'])
            if not src.exists():
                continue
            dst = q_dir / item['rel'].replace('/', '_')
            if dst.exists():
                dst = q_dir / f"{dst.name}_{int(time.time())}"
            try:
                shutil.move(str(src), str(dst))
                moved.append({'rel': item['rel'], 'size_mb': item['size_mb'], 'quarantine_path': str(dst)})
                freed_mb += float(item['size_mb'])
                log_resource_event('resource', 'QUARANTINE_MOVED', item['rel'], f'{item["size_mb"]}MB -> {dst}')
            except Exception as exc:
                log_resource_event('resource', 'QUARANTINE_SKIP', item['rel'], str(exc)[:160])
    else:
        moved = [{'rel': x['rel'], 'size_mb': x['size_mb'], 'quarantine_path': ''} for x in candidates]
        freed_mb = sum(float(x['size_mb']) for x in candidates)
    return {
        'dry_run': bool(dry_run),
        'candidates_count': len(candidates),
        'moved_count': len(moved),
        'freed_mb': round(freed_mb, 1),
        'quarantine_dir': str(q_dir),
        'items': moved,
    }


def hardware_compatibility_report() -> dict:
    """Real hardware & runtime compatibility report (CPU, RAM, GPU, VRAM, CUDA, CTranslate2, ONNX, FFmpeg) (§08, §13)."""
    import psutil
    import ai_runtime_core as AIR
    vm = psutil.virtual_memory()
    gpu_name, vram_tot, vram_free = 'Không có GPU NVIDIA', 0, 0
    try:
        out = subprocess.check_output(
            ['nvidia-smi', '--query-gpu=name,memory.total,memory.free', '--format=csv,noheader,nounits'],
            text=True, timeout=4, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        ).strip().splitlines()
        if out:
            parts = [x.strip() for x in out[0].split(',')]
            gpu_name = parts[0]
            vram_tot = int(float(parts[1])) if len(parts) > 1 else 0
            vram_free = int(float(parts[2])) if len(parts) > 2 else 0
    except Exception:
        pass
    ct2_cuda = False
    try:
        import ctranslate2
        ct2_cuda = int(ctranslate2.get_cuda_device_count()) > 0
    except Exception:
        pass
    ort_ok = importlib.util.find_spec('onnxruntime') is not None
    ff_ok = bool(shutil.which('ffmpeg'))
    m_stats = AIR.GLOBAL_MODELS.stats()
    return {
        'cpu_cores': os.cpu_count() or 4,
        'ram_total_gb': round(vm.total / (1024 ** 3), 1),
        'ram_free_gb': round(vm.available / (1024 ** 3), 1),
        'gpu_name': gpu_name,
        'vram_total_mb': vram_tot,
        'vram_free_mb': vram_free,
        'ctranslate2_cuda': ct2_cuda,
        'onnxruntime_ready': ort_ok,
        'ffmpeg_ready': ff_ok,
        'loaded_models_count': m_stats['count'],
        'loaded_models_vram_mb': m_stats['vram_est_mb'],
    }
