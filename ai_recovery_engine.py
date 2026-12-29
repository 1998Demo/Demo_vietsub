"""TunVN — AI Error Recovery & Quality Control Engine (§01–§19).

Centralized, production-grade error detection, validation, smart retry,
SQLite checkpointing, conflict detection, and quality control across:
  1. STT (Bóc phụ đề)           — STT_001..STT_016 + real WAV VAD gap check
  2. OCR (Nhận diện phụ đề)     — OCR_001..OCR_010 + STT/OCR cross-check
  3. Translation (Dịch thuật)   — TRANS_001..TRANS_022 + 3-step batch->5->1 retry
  4. TTS / Dubbing (Lồng tiếng) — TTS_001..TTS_020 + real PCM RMS/Peak/Duration check
  5. Pre-Export Quality Gate    — Combined S1/S2/A1 integrity check before render

Core classes:
  - AIJobManager
  - AIErrorManager
  - AIRetryManager
  - AIResultValidator
  - AICheckpointManager
"""
from contextlib import closing
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid
import wave

import numpy as np

CONFIG_DIR = Path.home() / '.dm_editor'
SETTINGS_PATH = CONFIG_DIR / 'ai_recovery_settings.json'
CHECKPOINT_DB_PATH = CONFIG_DIR / 'ai_recovery_checkpoints.db'

# ── ITEM / UNIT STATUSES (§01) ────────────────────────────────────────────────
class ItemStatus(str, Enum):
    PENDING = 'PENDING'
    PROCESSING = 'PROCESSING'
    SUCCESS = 'SUCCESS'
    FAILED = 'FAILED'
    WARNING = 'WARNING'
    RETRYING = 'RETRYING'
    CANCELLED = 'CANCELLED'
    STALE = 'STALE'
    SKIPPED = 'SKIPPED'


STATUS_LABELS_VI = {
    ItemStatus.PENDING.value: 'Chờ xử lý',
    ItemStatus.PROCESSING.value: 'Đang xử lý',
    ItemStatus.SUCCESS.value: 'Thành công',
    ItemStatus.FAILED.value: 'Thất bại',
    ItemStatus.WARNING.value: 'Cần kiểm tra',
    ItemStatus.RETRYING.value: 'Đang chạy lại',
    ItemStatus.CANCELLED.value: 'Đã hủy',
    ItemStatus.STALE.value: 'Kết quả đã cũ',
    ItemStatus.SKIPPED.value: 'Bỏ qua',
}

STATUS_COLORS = {
    ItemStatus.SUCCESS.value: '#50E3BE',
    ItemStatus.FAILED.value: '#FF5268',
    ItemStatus.WARNING.value: '#FFB547',
    ItemStatus.RETRYING.value: '#479BFF',
    ItemStatus.PROCESSING.value: '#479BFF',
    ItemStatus.PENDING.value: '#A0AAB5',
    ItemStatus.STALE.value: '#FFB547',
    ItemStatus.CANCELLED.value: '#808895',
    ItemStatus.SKIPPED.value: '#808895',
}

# ── DEFAULT SETTINGS (§18) ────────────────────────────────────────────────────
DEFAULT_RECOVERY_SETTINGS = {
    'auto_check_stt': True,
    'auto_check_translate': True,
    'auto_check_tts': True,
    'auto_retry_transient': True,
    'max_retries': 2,
    'retry_failed_only': True,
    'protect_manual_edits': True,
    'keep_valid_results': True,
    'save_checkpoints': True,
    'mark_timeline_errors': True,
    'notify_bell': True,
    'show_dialog_on_errors': True,
    'auto_close_on_success': True,
    'auto_close_on_error': False,
    'tts_stt_backcheck': False,
    'allow_paid_fallback': False,
}

# ── COMPLETE ERROR CODE CATALOG (§03, §04, §05, §07) ─────────────────────────
# code -> (label_vi, default_severity, retryable, suggestion_vi)
ERROR_CATALOG = {
    # STT (§03)
    'STT_001': ('Có giọng nói nhưng không tạo được phụ đề', ItemStatus.FAILED.value, True, 'Bóc lại riêng đoạn thời gian này với ngữ cảnh ±0.8s và ngưỡng VAD nhạy hơn.'),
    'STT_002': ('Nội dung phụ đề trống', ItemStatus.FAILED.value, True, 'Bóc lại đoạn này hoặc xóa nếu là khoảng lặng.'),
    'STT_003': ('Phụ đề bị lặp bất thường', ItemStatus.WARNING.value, True, 'Bóc lại với bộ lọc Clean STT / chống lặp hallucination.'),
    'STT_004': ('Thời gian bắt đầu không hợp lệ', ItemStatus.FAILED.value, False, 'Chỉnh sửa lại mốc bắt đầu trên Timeline.'),
    'STT_005': ('Thời gian kết thúc không hợp lệ', ItemStatus.FAILED.value, False, 'Chỉnh sửa lại mốc kết thúc lớn hơn mốc bắt đầu.'),
    'STT_006': ('Phụ đề vượt quá thời lượng video', ItemStatus.WARNING.value, False, 'Cắt gọn mốc kết thúc về đúng thời lượng video.'),
    'STT_007': ('Phụ đề bị chồng thời gian', ItemStatus.WARNING.value, False, 'Điều chỉnh mốc thời gian tránh chồng với câu kế tiếp.'),
    'STT_008': ('Độ tin cậy nhận diện thấp', ItemStatus.WARNING.value, True, 'Nghe lại đoạn âm thanh gốc và sửa tay hoặc bóc lại bằng model lớn hơn.'),
    'STT_009': ('Ngôn ngữ nhận diện có dấu hiệu sai', ItemStatus.WARNING.value, True, 'Chọn đúng ngôn ngữ nói thay vì Auto và bóc lại đoạn này.'),
    'STT_010': ('Khoảng trống nghi ngờ bỏ sót lời thoại', ItemStatus.WARNING.value, True, 'Nghe kiểm tra vùng nghi ngờ và bấm Bóc lại riêng phân đoạn.'),
    'STT_011': ('Model STT không tải được', ItemStatus.FAILED.value, False, 'Kiểm tra thư mục models/stt_whisper hoặc tải lại model STT.'),
    'STT_012': ('GPU không đủ bộ nhớ khi chạy STT', ItemStatus.FAILED.value, True, 'Giảm batch/beam size hoặc chuyển thiết bị sang CPU.'),
    'STT_013': ('Tác vụ STT vượt quá thời gian chờ', ItemStatus.FAILED.value, True, 'Thử bóc lại riêng phân đoạn ngắn hơn.'),
    'STT_014': ('Không giải mã được audio', ItemStatus.FAILED.value, False, 'Kiểm tra file video/audio nguồn và FFmpeg.'),
    'STT_015': ('Nội dung có dấu hiệu nhận diện sai', ItemStatus.WARNING.value, True, 'Nghe lại audio gốc và hiệu đính câu này.'),
    'STT_016': ('Phân đoạn cuối chưa được xử lý', ItemStatus.WARNING.value, True, 'Bóc bổ sung riêng phân đoạn cuối video.'),
    # OCR (§04)
    'OCR_001': ('Phát hiện vùng chữ nhưng không đọc được', ItemStatus.FAILED.value, True, 'Quét lại đoạn này với mật độ frame cao hơn và tăng tương phản.'),
    'OCR_002': ('Chữ nhận diện bị thiếu ký tự', ItemStatus.WARNING.value, True, 'Mở rộng nhẹ vùng nhận diện và quét lại.'),
    'OCR_003': ('Ký tự bị nhận dạng sai bất thường', ItemStatus.WARNING.value, True, 'Kiểm tra trực tiếp trên frame video và sửa thủ công.'),
    'OCR_004': ('Không nhận diện đủ hai dòng phụ đề', ItemStatus.WARNING.value, True, 'Mở rộng chiều cao vùng ROI OCR và quét lại đoạn lỗi.'),
    'OCR_005': ('Bỏ sót phụ đề xuất hiện ngắn', ItemStatus.WARNING.value, True, 'Tăng FPS quét tại vùng nghi ngờ.'),
    'OCR_006': ('Chữ bị lặp giữa nhiều frame', ItemStatus.WARNING.value, False, 'Gộp các clip OCR trùng lặp liên tiếp.'),
    'OCR_007': ('Sai vùng nhận diện OCR', ItemStatus.WARNING.value, False, 'Chỉnh lại khung vùng phụ đề trên Preview.'),
    'OCR_008': ('Độ tin cậy OCR thấp', ItemStatus.WARNING.value, True, 'Đối chiếu với STT hoặc kiểm tra trực tiếp hình ảnh.'),
    'OCR_009': ('Model OCR bị thiếu', ItemStatus.FAILED.value, False, 'Cài đặt Tesseract hoặc bộ model PP-OCR trong TunVN.'),
    'OCR_010': ('Không đọc được frame video', ItemStatus.FAILED.value, False, 'Kiểm tra file video nguồn có bị hỏng frame không.'),
    # Translation (§05)
    'TRANS_001': ('Câu chưa được dịch', ItemStatus.FAILED.value, True, 'Chạy lại dịch riêng câu này (giữ nguyên các câu đã thành công).'),
    'TRANS_002': ('Bản dịch trống', ItemStatus.FAILED.value, True, 'Dịch lại câu này với ngữ cảnh ±5 câu.'),
    'TRANS_003': ('Bản dịch giống nguyên văn bản gốc', ItemStatus.WARNING.value, True, 'Kiểm tra xem có phải tên riêng không, nếu không hãy bấm Dịch lại.'),
    'TRANS_004': ('Còn nhiều ký tự ngôn ngữ nguồn', ItemStatus.FAILED.value, True, 'Dịch lại câu này sang tiếng Việt tự nhiên.'),
    'TRANS_005': ('Thiếu ID câu trong kết quả AI', ItemStatus.FAILED.value, True, 'Tự động đưa câu thiếu ID vào hàng đợi dịch lại nhóm nhỏ.'),
    'TRANS_006': ('Trùng ID câu', ItemStatus.FAILED.value, True, 'Loại bản trùng và dịch lại đúng ID bị ảnh hưởng.'),
    'TRANS_007': ('Sai thứ tự câu', ItemStatus.WARNING.value, False, 'Sắp xếp lại theo timecode trên Timeline.'),
    'TRANS_008': ('Model trả về JSON không hợp lệ', ItemStatus.FAILED.value, True, 'Chia nhỏ lô (≤5 câu hoặc 1 câu) và gửi lại.'),
    'TRANS_009': ('Bản dịch bị cắt giữa chừng', ItemStatus.FAILED.value, True, 'Dịch lại riêng câu này để đảm bảo đủ ý.'),
    'TRANS_010': ('Có dấu hiệu thiếu ý', ItemStatus.WARNING.value, True, 'Đối chiếu bản gốc và dịch lại nếu cần.'),
    'TRANS_011': ('Có nội dung không liên quan / chú thích thừa', ItemStatus.WARNING.value, True, 'Xóa phần thừa hoặc dịch lại.'),
    'TRANS_012': ('Xưng hô thiếu nhất quán', ItemStatus.WARNING.value, False, 'Kiểm tra lại đại từ xưng hô theo quan hệ nhân vật.'),
    'TRANS_013': ('Tên nhân vật không nhất quán', ItemStatus.WARNING.value, False, 'Đồng nhất tên nhân vật trong toàn bộ track.'),
    'TRANS_014': ('Sai số liệu hoặc đơn vị so với bản gốc', ItemStatus.WARNING.value, True, 'Kiểm tra lại con số/đơn vị giữa câu gốc và bản dịch.'),
    'TRANS_015': ('Vượt ngưỡng tốc độ đọc CPS', ItemStatus.WARNING.value, False, 'Rút gọn lời thoại tự nhiên hơn để kịp nhịp đọc/lồng tiếng.'),
    'TRANS_016': ('Model dịch không phản hồi', ItemStatus.FAILED.value, True, 'Thử lại sau vài giây hoặc kiểm tra trạng thái model.'),
    'TRANS_017': ('Ollama chưa hoạt động', ItemStatus.FAILED.value, False, 'Khởi động ứng dụng Ollama tại 127.0.0.1:11434 rồi bấm Kiểm tra lại.'),
    'TRANS_018': ('Model dịch chưa được cài', ItemStatus.FAILED.value, False, 'Chạy Cai_Qwen3.cmd để tải model qwen3:8b hoặc qwen3:4b.'),
    'TRANS_019': ('API trả về lỗi hạn mức / Quota', ItemStatus.FAILED.value, False, 'Kiểm tra hạn mức API hoặc chuyển sang Qwen3 Local Offline.'),
    'TRANS_020': ('Kết nối bị gián đoạn', ItemStatus.FAILED.value, True, 'Kiểm tra mạng/local server và chạy lại các câu chưa xong.'),
    'TRANS_021': ('GPU hoặc RAM không đủ cho model dịch', ItemStatus.FAILED.value, True, 'Giảm kích thước lô hoặc chuyển sang qwen3:4b / CPU.'),
    'TRANS_022': ('Bản dịch sai ngôn ngữ đích', ItemStatus.FAILED.value, True, 'Dịch lại câu này sang đúng ngôn ngữ đích.'),
    # TTS / Dubbing (§07)
    'TTS_001': ('Không tạo được file âm thanh', ItemStatus.FAILED.value, True, 'Chạy lại lồng tiếng riêng câu này.'),
    'TTS_002': ('File âm thanh 0 byte', ItemStatus.FAILED.value, True, 'Xóa file rỗng và tạo lại audio cho câu này.'),
    'TTS_003': ('File âm thanh bị hỏng', ItemStatus.FAILED.value, True, 'Tạo lại audio và kiểm tra lại định dạng WAV.'),
    'TTS_004': ('Không giải mã được audio', ItemStatus.FAILED.value, True, 'Kiểm tra FFmpeg/codec và lồng tiếng lại câu này.'),
    'TTS_005': ('Audio không có tiếng nói (im lặng)', ItemStatus.FAILED.value, True, 'Kiểm tra ký tự đặc biệt trong câu và lồng tiếng lại.'),
    'TTS_006': ('Audio quá ngắn bất thường', ItemStatus.WARNING.value, True, 'Nghe thử xem có bị mất chữ cuối câu không, bấm Lồng tiếng lại nếu thiếu.'),
    'TTS_007': ('Audio vượt thời lượng phụ đề', ItemStatus.WARNING.value, True, 'Cắt khoảng lặng thừa, tăng tốc nhẹ bảo toàn cao độ hoặc rút gọn lời thoại.'),
    'TTS_008': ('Audio chồng lên câu tiếp theo', ItemStatus.WARNING.value, True, 'Tối ưu tốc độ đọc hoặc chỉnh lại mốc kết thúc để không đè câu sau.'),
    'TTS_009': ('Audio lệch thời gian bắt đầu', ItemStatus.WARNING.value, False, 'Căn lại vị trí bắt đầu trên track A1 khớp với phụ đề.'),
    'TTS_010': ('Không tìm thấy model giọng đọc', ItemStatus.FAILED.value, False, 'Kiểm tra thư mục models/tts hoặc chạy Cai_TTS.cmd.'),
    'TTS_011': ('Giọng đọc chưa thiết lập', ItemStatus.FAILED.value, False, 'Chọn giọng đọc hợp lệ trong cửa sổ Lồng tiếng.'),
    'TTS_012': ('Model TTS trả về lỗi', ItemStatus.FAILED.value, True, 'Thử lồng tiếng lại câu này hoặc kiểm tra nội dung ký tự lạ.'),
    'TTS_013': ('Lồng tiếng bị quá thời gian chờ (Timeout)', ItemStatus.FAILED.value, True, 'Chạy lại riêng câu này.'),
    'TTS_014': ('Lỗi bộ nhớ (RAM/VRAM) khi lồng tiếng', ItemStatus.FAILED.value, True, 'Giảm số luồng đồng thời, giải phóng cache hoặc chuyển CPU.'),
    'TTS_015': ('Nội dung đọc chưa cập nhật sau khi sửa phụ đề', ItemStatus.STALE.value, True, 'Lồng tiếng lại riêng câu này để khớp bản dịch mới.'),
    'TTS_016': ('Âm thanh bị vỡ tiếng (Clipping)', ItemStatus.WARNING.value, True, 'Giảm gain hoặc tạo lại với bộ giới hạn chuẩn hóa âm lượng.'),
    'TTS_017': ('Audio có khoảng im lặng bất thường', ItemStatus.WARNING.value, True, 'Nghe kiểm tra và cắt khoảng lặng dư.'),
    'TTS_018': ('Thiếu câu lồng tiếng', ItemStatus.FAILED.value, True, 'Chạy lồng tiếng bổ sung riêng câu bị thiếu.'),
    'TTS_019': ('Sai cấu hình giọng nhân vật', ItemStatus.FAILED.value, False, 'Kiểm tra lại phân công giọng nam/nữ cho nhân vật.'),
    'TTS_020': ('Audio có dấu hiệu đọc thiếu nội dung', ItemStatus.WARNING.value, True, 'Nghe thử audio và tạo lại nếu bị đọc thiếu từ.'),
}

NON_RETRYABLE_PATTERNS = (
    'chưa cài model', 'model not found', 'model chưa được cài', 'sai api key',
    'invalid api key', 'api_key_invalid', 'quota', 'hết hạn mức', 'resource_exhausted',
    'permission denied', 'không có quyền', 'file not found', 'không tìm thấy file',
    'no space left', 'không đủ dung lượng', 'ollama chưa hoạt động', 'connection refused',
)

_SECRET_RE = re.compile(
    r'(AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}|Bearer\s+[0-9A-Za-z\._\-]{12,}|'
    r'(?:api[_-]?key|token|password|secret)\s*[=:]\s*[^\s,;]+)',
    re.IGNORECASE,
)


def sanitize_log_text(text: str) -> str:
    """Strip API keys, tokens, and passwords so credentials NEVER enter logs or checkpoints (§02)."""
    if not text:
        return ''
    return _SECRET_RE.sub('[REDACTED]', str(text))


def compute_text_version(text: str, a_ms: int = 0, b_ms: int = 0) -> str:
    raw = f'{int(a_ms)}|{int(b_ms)}|{str(text or "").strip()}'
    return hashlib.sha1(raw.encode('utf-8', errors='replace')).hexdigest()[:12]


def compute_video_fingerprint(file_path: str) -> str:
    if not file_path:
        return ''
    p = Path(file_path)
    try:
        st = p.stat()
        sig = f'{str(p.resolve()).lower()}|{st.st_size}|{int(st.st_mtime)}'
    except OSError:
        sig = str(file_path).lower()
    return hashlib.sha1(sig.encode('utf-8', errors='replace')).hexdigest()[:16]


def fmt_tc(ms: int) -> str:
    ms = max(0, int(ms or 0))
    s, rem = divmod(ms, 1000)
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f'{h:02d}:{m:02d}:{s:02d}.{rem:03d}'
    return f'{m:02d}:{s:02d}.{rem:03d}'


def load_recovery_settings() -> dict:
    cfg = dict(DEFAULT_RECOVERY_SETTINGS)
    if SETTINGS_PATH.is_file():
        try:
            raw = json.loads(SETTINGS_PATH.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                for k, v in raw.items():
                    if k in cfg:
                        cfg[k] = v
        except Exception:
            pass
    return cfg


def save_recovery_settings(cfg: dict) -> dict:
    out = dict(DEFAULT_RECOVERY_SETTINGS)
    for k in out:
        if k in cfg:
            out[k] = cfg[k]
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_PATH.with_suffix('.tmp')
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(SETTINGS_PATH)
    return out


# ── DATA RECORDS (§02) ────────────────────────────────────────────────────────
@dataclass
class AIErrorRecord:
    job_id: str = ''
    project_id: str = ''
    video_id: str = ''
    track_id: str = ''
    subtitle_id: str = ''
    segment_id: str = ''
    index_no: int = 0
    start_ms: int = 0
    end_ms: int = 0
    source_text: str = ''
    translated_text: str = ''
    dub_text: str = ''
    module: str = ''       # 'stt' | 'ocr' | 'translate' | 'tts' | 'export'
    model: str = ''
    error_code: str = ''
    error_message: str = ''
    probable_cause: str = ''
    retry_count: int = 0
    occurred_at: str = ''
    status: str = ItemStatus.FAILED.value
    suggestion: str = ''
    input_version: str = ''
    audio_file: str = ''

    def __post_init__(self):
        if not self.occurred_at:
            self.occurred_at = datetime.now().isoformat(timespec='seconds')
        self.error_message = sanitize_log_text(self.error_message)
        self.probable_cause = sanitize_log_text(self.probable_cause)
        if self.error_code in ERROR_CATALOG:
            lbl, sev, _ret, sug = ERROR_CATALOG[self.error_code]
            if not self.error_message:
                self.error_message = lbl
            if not self.suggestion:
                self.suggestion = sug
            if not self.status:
                self.status = sev

    @property
    def is_retryable(self) -> bool:
        info = ERROR_CATALOG.get(self.error_code)
        if info is not None and not info[2]:
            return False
        low = (self.error_message + ' ' + self.probable_cause).lower()
        return not any(p in low for p in NON_RETRYABLE_PATTERNS)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AIJobSummary:
    job_id: str
    module: str            # 'stt' | 'ocr' | 'translate' | 'tts' | 'export'
    video_name: str = ''
    video_id: str = ''
    track_id: str = ''
    model: str = ''
    total_items: int = 0
    processed_items: int = 0
    success_count: int = 0
    failed_count: int = 0
    warning_count: int = 0
    skipped_count: int = 0
    retry_total: int = 0
    elapsed_s: float = 0.0
    status: str = ItemStatus.PENDING.value
    created_at: str = ''
    updated_at: str = ''

    def __post_init__(self):
        now = datetime.now().isoformat(timespec='seconds')
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    @property
    def is_100_clean(self) -> bool:
        return self.total_items > 0 and self.failed_count == 0 and self.processed_items >= self.total_items

    def headline_vi(self) -> str:
        mod_vi = {
            'stt': 'Bóc phụ đề', 'ocr': 'Nhận diện OCR',
            'translate': 'Dịch thuật', 'tts': 'Lồng tiếng', 'export': 'Kiểm tra xuất video',
        }.get(self.module, self.module)
        if self.failed_count > 0:
            return f'{mod_vi}: {self.success_count}/{self.total_items} thành công, còn {self.failed_count} lỗi' + (
                f', {self.warning_count} cần kiểm tra' if self.warning_count else ''
            )
        if self.warning_count > 0:
            return f'{mod_vi} hoàn tất ({self.success_count}/{self.total_items}), có {self.warning_count} mục cần kiểm tra.'
        return f'{mod_vi} hoàn tất sạch {self.success_count}/{self.total_items} câu.'


# ── SQLITE CHECKPOINT MANAGER (§16) ──────────────────────────────────────────
class AICheckpointManager:
    """Local SQLite checkpointing for AI jobs, per-item valid results, and error records.
    Survives unexpected app exit, validates video/file/model compatibility, and wipes cleanly on workspace reset."""

    def __init__(self, db_path: Path = None):
        self.db_path = Path(db_path) if db_path else CHECKPOINT_DB_PATH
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
                    conn.executescript('''
                    CREATE TABLE IF NOT EXISTS ai_jobs (
                        job_id TEXT PRIMARY KEY,
                        module TEXT,
                        video_id TEXT,
                        video_name TEXT,
                        track_id TEXT,
                        model TEXT,
                        config_sig TEXT,
                        total_items INTEGER DEFAULT 0,
                        processed_items INTEGER DEFAULT 0,
                        success_count INTEGER DEFAULT 0,
                        failed_count INTEGER DEFAULT 0,
                        warning_count INTEGER DEFAULT 0,
                        retry_total INTEGER DEFAULT 0,
                        elapsed_s REAL DEFAULT 0.0,
                        status TEXT,
                        created_at TEXT,
                        updated_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS ai_items (
                        job_id TEXT,
                        item_id TEXT,
                        track_id TEXT,
                        start_ms INTEGER,
                        end_ms INTEGER,
                        input_version TEXT,
                        status TEXT,
                        result_json TEXT,
                        error_code TEXT,
                        error_message TEXT,
                        retry_count INTEGER DEFAULT 0,
                        updated_at TEXT,
                        PRIMARY KEY (job_id, item_id)
                    );
                ''')

    def save_job(self, summary: AIJobSummary, config_sig: str = ''):
        now = datetime.now().isoformat(timespec='seconds')
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute('''
                    INSERT OR REPLACE INTO ai_jobs (
                        job_id, module, video_id, video_name, track_id, model, config_sig,
                        total_items, processed_items, success_count, failed_count, warning_count,
                        retry_total, elapsed_s, status, created_at, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ''', (
                    summary.job_id, summary.module, summary.video_id, summary.video_name,
                    summary.track_id, summary.model, config_sig,
                    summary.total_items, summary.processed_items, summary.success_count,
                    summary.failed_count, summary.warning_count, summary.retry_total,
                    summary.elapsed_s, summary.status, summary.created_at, now,
                ))

    def save_item(self, job_id: str, item_id: str, track_id: str, start_ms: int, end_ms: int,
                  input_version: str, status: str, result_obj=None, error_code: str = '',
                  error_message: str = '', retry_count: int = 0):
        now = datetime.now().isoformat(timespec='seconds')
        res_s = json.dumps(result_obj, ensure_ascii=False) if result_obj is not None else ''
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute('''
                    INSERT OR REPLACE INTO ai_items (
                        job_id, item_id, track_id, start_ms, end_ms, input_version,
                        status, result_json, error_code, error_message, retry_count, updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ''', (
                    job_id, str(item_id), track_id, int(start_ms or 0), int(end_ms or 0),
                    str(input_version or ''), str(status), res_s, str(error_code or ''),
                    sanitize_log_text(error_message), int(retry_count or 0), now,
                ))

    def find_resumable_jobs(self, video_id: str = None, module: str = None, config_sig: str = None) -> list:
        q = "SELECT * FROM ai_jobs WHERE status IN ('PROCESSING', 'FAILED', 'WARNING', 'CANCELLED', 'PENDING')"
        args = []
        if video_id:
            q += " AND video_id = ?"
            args.append(video_id)
        if module:
            q += " AND module = ?"
            args.append(module)
        if config_sig:
            q += " AND config_sig = ?"
            args.append(config_sig)
        q += " ORDER BY updated_at DESC LIMIT 20"
        with self._lock:
            with closing(self._connect()) as conn:
                return [dict(r) for r in conn.execute(q, args).fetchall()]

    def load_job_items(self, job_id: str) -> dict:
        out = {}
        with self._lock:
            with closing(self._connect()) as conn:
                for r in conn.execute("SELECT * FROM ai_items WHERE job_id = ?", (job_id,)).fetchall():
                    d = dict(r)
                    if d.get('result_json'):
                        try:
                            d['result'] = json.loads(d['result_json'])
                        except Exception:
                            d['result'] = None
                    else:
                        d['result'] = None
                    out[d['item_id']] = d
        return out

    def clear_for_video(self, video_id: str):
        if not video_id:
            return
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    jids = [r['job_id'] for r in conn.execute(
                        "SELECT job_id FROM ai_jobs WHERE video_id = ?", (video_id,)
                    ).fetchall()]
                    for jid in jids:
                        conn.execute("DELETE FROM ai_items WHERE job_id = ?", (jid,))
                    conn.execute("DELETE FROM ai_jobs WHERE video_id = ?", (video_id,))

    def clear_job(self, job_id: str):
        with self._lock:
            with closing(self._connect()) as conn:
                with conn:
                    conn.execute("DELETE FROM ai_items WHERE job_id = ?", (job_id,))
                    conn.execute("DELETE FROM ai_jobs WHERE job_id = ?", (job_id,))


# ── REAL RESULT VALIDATOR (§03, §04, §05, §07, §17) ──────────────────────────
_CJK_RE = re.compile(r'[\u4e00-\u9fff\u3400-\u4dbf]')
_VI_CHAR_RE = re.compile(r'[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]', re.IGNORECASE)
_NUM_RE = re.compile(r'\d+(?:[.,]\d+)?')
_REPEAT_WORD_RE = re.compile(r'\b(\w{2,})(?:\s+\1){3,}\b', re.IGNORECASE)


def _read_wav_metrics(wav_path: str) -> dict:
    """Real PCM audio probe for WAV files (duration, sample_rate, channels, rms_db, peak, speech_ratio)."""
    info = {
        'exists': False, 'size': 0, 'decodable': False, 'duration_ms': 0,
        'sample_rate': 0, 'channels': 0, 'rms': 0.0, 'peak': 0.0, 'speech_ratio': 0.0,
    }
    p = Path(wav_path)
    if not p.is_file():
        return info
    info['exists'] = True
    info['size'] = p.stat().st_size
    if info['size'] == 0:
        return info
    try:
        with wave.open(str(p), 'rb') as wf:
            ch = wf.getnchannels()
            sr = wf.getframerate()
            sw = wf.getsampwidth()
            n_frames = wf.getnframes()
            info['channels'] = ch
            info['sample_rate'] = sr
            info['duration_ms'] = int(round(1000.0 * n_frames / max(1, sr)))
            raw = wf.readframes(min(n_frames, sr * 120))  # cap at 120s for safety
        if sw == 2 and raw:
            arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            if ch > 1:
                arr = arr.reshape(-1, ch).mean(axis=1)
            info['rms'] = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
            info['peak'] = float(np.max(np.abs(arr))) if arr.size else 0.0
            # Frame-level energy VAD (30ms windows)
            win = max(1, int(sr * 0.03))
            n_win = arr.size // win
            if n_win > 0:
                frames = arr[:n_win * win].reshape(n_win, win)
                f_rms = np.sqrt(np.mean(frames * frames, axis=1))
                info['speech_ratio'] = float(np.mean(f_rms > 0.015))
            info['decodable'] = True
        elif n_frames > 0:
            info['decodable'] = True
    except Exception:
        info['decodable'] = False
    return info


def detect_vad_speech_gaps(wav_path: str, clips: list, total_dur_ms: int,
                           min_gap_ms: int = 2500, rms_thresh: float = 0.022) -> list:
    """Real energy + zero-crossing-rate VAD scanner (§03):
    Finds time intervals NOT covered by any STT clip that contain speech-like energy (not silence/steady hum)."""
    if not wav_path or not Path(wav_path).is_file():
        return []
    try:
        with wave.open(str(wav_path), 'rb') as wf:
            sr = wf.getframerate()
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            n_frames = wf.getnframes()
            if sw != 2 or sr <= 0 or n_frames <= 0:
                return []
            raw = wf.readframes(n_frames)
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if ch > 1:
            arr = arr.reshape(-1, ch).mean(axis=1)
    except Exception:
        return []

    win_ms = 50
    win = max(1, int(sr * win_ms / 1000.0))
    n_win = arr.size // win
    if n_win <= 0:
        return []
    frames = arr[:n_win * win].reshape(n_win, win)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    # Zero-crossing rate helps separate speech (moderate ZCR + dynamic RMS) from pure silence/DC
    zcr = np.mean(np.abs(np.diff(np.signbit(frames).astype(np.int8), axis=1)), axis=1)
    speech_mask = (rms > rms_thresh) & (zcr > 0.015) & (zcr < 0.45)

    # Mark covered windows from existing STT clips
    covered = np.zeros(n_win, dtype=bool)
    for c in clips:
        a = max(0, int((int(c.get('a', 0)) - 250) // win_ms))
        b = min(n_win, int((int(c.get('b', 0)) + 250) // win_ms) + 1)
        covered[a:b] = True

    uncovered_speech = speech_mask & (~covered)
    gaps = []
    in_seg = False
    seg_start = 0
    for i, flag in enumerate(uncovered_speech):
        if flag and not in_seg:
            in_seg = True
            seg_start = i
        elif not flag and in_seg:
            in_seg = False
            dur = (i - seg_start) * win_ms
            if dur >= min_gap_ms:
                gaps.append((seg_start * win_ms, i * win_ms))
    if in_seg:
        dur = (n_win - seg_start) * win_ms
        if dur >= min_gap_ms:
            gaps.append((seg_start * win_ms, min(total_dur_ms or n_win * win_ms, n_win * win_ms)))
    return gaps


class AIResultValidator:
    """Fast, ID-indexed real validator for STT, OCR, Translation, TTS, and Pre-Export."""

    def validate_stt(self, clips: list, duration_ms: int, job_id: str = '', video_id: str = '',
                     track_id: str = 'S1', model: str = '', audio_wav: str = '') -> list:
        errors = []
        ordered = sorted(clips or [], key=lambda c: int(c.get('a', 0)))
        prev_b = -1
        for idx, c in enumerate(ordered, 1):
            cid = str(c.get('id', f'stt_{idx}'))
            a = int(c.get('a', 0))
            b = int(c.get('b', 0))
            txt = str(c.get('text') or '').strip()
            ver = compute_text_version(txt, a, b)

            def _add(code, msg='', status=None):
                sev = status or ERROR_CATALOG[code][1]
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id, subtitle_id=cid,
                    index_no=idx, start_ms=a, end_ms=b, source_text=txt,
                    module='stt', model=model, error_code=code, error_message=msg,
                    status=sev, input_version=ver,
                ))

            if a < 0:
                _add('STT_004', f'Mốc bắt đầu âm ({a} ms)')
            if b <= a:
                _add('STT_005', f'Mốc kết thúc ({b} ms) <= bắt đầu ({a} ms)')
            if duration_ms > 0 and b > duration_ms + 500:
                _add('STT_006', f'Vượt thời lượng video ({fmt_tc(b)} > {fmt_tc(duration_ms)})')
            if prev_b > a + 80:
                _add('STT_007', f'Chồng thời gian với câu trước ({fmt_tc(a)} < {fmt_tc(prev_b)})')
            if not txt:
                _add('STT_002', 'Phụ đề bóc ra bị trống')
            elif _REPEAT_WORD_RE.search(txt):
                _add('STT_003', f'Lặp từ bất thường: "{txt[:45]}"')
            conf = c.get('confidence')
            if conf is not None and float(conf) < 0.45:
                _add('STT_008', f'Độ tin cậy thấp ({float(conf):.2f})')
            prev_b = max(prev_b, b)

        # Real VAD check for missed speech segments (§03 STT_010)
        if audio_wav:
            for g_a, g_b in detect_vad_speech_gaps(audio_wav, ordered, duration_ms):
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id,
                    segment_id=f'gap_{g_a}_{g_b}', index_no=0, start_ms=g_a, end_ms=g_b,
                    module='stt', model=model, error_code='STT_010',
                    error_message=f'Phát hiện giọng nói chưa có phụ đề ({fmt_tc(g_a)} – {fmt_tc(g_b)})',
                    status=ItemStatus.WARNING.value,
                ))
        if duration_ms > 15000 and ordered and (duration_ms - int(ordered[-1].get('b', 0))) > 12000 and audio_wav:
            tail_gaps = detect_vad_speech_gaps(audio_wav, ordered, duration_ms, min_gap_ms=1500)
            for g_a, g_b in tail_gaps:
                if g_a >= int(ordered[-1].get('b', 0)):
                    errors.append(AIErrorRecord(
                        job_id=job_id, video_id=video_id, track_id=track_id,
                        segment_id=f'tail_{g_a}_{g_b}', start_ms=g_a, end_ms=g_b,
                        module='stt', model=model, error_code='STT_016',
                        error_message=f'Phân đoạn cuối ({fmt_tc(g_a)} – {fmt_tc(g_b)}) có tiếng nói chưa được bóc',
                        status=ItemStatus.WARNING.value,
                    ))
                    break
        return errors

    def validate_ocr(self, clips: list, duration_ms: int, job_id: str = '', video_id: str = '',
                     track_id: str = 'S1', model: str = '') -> list:
        errors = []
        ordered = sorted(clips or [], key=lambda c: int(c.get('a', 0)))
        prev_txt = ''
        for idx, c in enumerate(ordered, 1):
            cid = str(c.get('id', f'ocr_{idx}'))
            a, b = int(c.get('a', 0)), int(c.get('b', 0))
            txt = str(c.get('text') or '').strip()
            if not txt:
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id, subtitle_id=cid,
                    index_no=idx, start_ms=a, end_ms=b, module='ocr', model=model,
                    error_code='OCR_001', status=ItemStatus.FAILED.value,
                ))
            elif txt == prev_txt and len(txt) > 3:
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id, subtitle_id=cid,
                    index_no=idx, start_ms=a, end_ms=b, source_text=txt, module='ocr', model=model,
                    error_code='OCR_006', status=ItemStatus.WARNING.value,
                ))
            conf = c.get('confidence')
            if conf is not None and float(conf) < 0.50:
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id, subtitle_id=cid,
                    index_no=idx, start_ms=a, end_ms=b, source_text=txt, module='ocr', model=model,
                    error_code='OCR_008', error_message=f'Độ tin cậy OCR thấp ({float(conf):.2f})',
                    status=ItemStatus.WARNING.value,
                ))
            prev_txt = txt
        return errors

    def validate_translation(self, src_clips: list, dst_clips: list, job_id: str = '',
                             video_id: str = '', track_id: str = 'S2', model: str = '',
                             target_lang: str = 'vi', cps_limit: float = 19.0) -> list:
        """O(N) ID-indexed validation comparing every source clip against translated track (§05)."""
        errors = []
        dst_by_pair = {}
        dup_pairs = set()
        for d in (dst_clips or []):
            pk = str(d.get('pair') or d.get('id') or '')
            if not pk:
                continue
            if pk in dst_by_pair:
                dup_pairs.add(pk)
            dst_by_pair[pk] = d

        ordered_src = sorted(src_clips or [], key=lambda c: int(c.get('a', 0)))
        for idx, s in enumerate(ordered_src, 1):
            sid = str(s.get('id') or '')
            pk = str(s.get('pair') or sid)
            a, b = int(s.get('a', 0)), int(s.get('b', 0))
            stxt = str(s.get('text') or '').strip()
            ver = compute_text_version(stxt, a, b)

            def _add(code, dtxt='', msg='', status=None):
                sev = status or ERROR_CATALOG[code][1]
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id, subtitle_id=sid,
                    segment_id=pk, index_no=idx, start_ms=a, end_ms=b,
                    source_text=stxt, translated_text=dtxt,
                    module='translate', model=model, error_code=code, error_message=msg,
                    status=sev, input_version=ver,
                ))

            if pk in dup_pairs:
                _add('TRANS_006', '', f'Trùng ID/pair "{pk}" trên track {track_id}')

            d = dst_by_pair.get(pk)
            if d is None:
                _add('TRANS_001', '', f'Thiếu bản dịch cho câu #{idx}')
                continue

            dtxt = str(d.get('text') or '').strip()
            if not dtxt:
                _add('TRANS_002', dtxt, f'Bản dịch câu #{idx} bị trống')
                continue

            if d.get('obsolete'):
                _add('TRANS_001', dtxt, 'Câu nguồn đã thay đổi — bản dịch hiện tại đã cũ', status=ItemStatus.STALE.value)
                continue

            # Leftover source CJK characters when target is Vietnamese
            if target_lang.startswith('vi'):
                cjk_cnt = len(_CJK_RE.findall(dtxt))
                if cjk_cnt >= 2 or (cjk_cnt >= 1 and len(dtxt) <= 6):
                    _add('TRANS_004', dtxt, f'Còn {cjk_cnt} ký tự chữ Hán chưa dịch')
                    continue

            # Identical to source: distinguish proper nouns/numbers (WARNING) vs full sentence (FAILED)
            if stxt and dtxt == stxt:
                if len(stxt) <= 12 and not _CJK_RE.search(stxt):
                    _add('TRANS_003', dtxt, 'Giống bản gốc (có thể là tên riêng/số)', status=ItemStatus.WARNING.value)
                else:
                    _add('TRANS_003', dtxt, 'Bản dịch giống hệt bản gốc chưa được dịch', status=ItemStatus.FAILED.value)
                continue

            # Number mismatch check (§05 TRANS_014)
            s_nums = _NUM_RE.findall(stxt)
            d_nums = _NUM_RE.findall(dtxt)
            if s_nums and len(s_nums) <= 3 and not any(n in d_nums for n in s_nums):
                # Only warn if none of the Arabic digits survived (might be written in words -> WARNING, not FAILED)
                _add('TRANS_014', dtxt, f'Số liệu gốc {s_nums} khác bản dịch {d_nums}', status=ItemStatus.WARNING.value)

            # CPS check (§05 TRANS_015 -> WARNING)
            dur_s = max(0.35, (b - a) / 1000.0)
            cps = len(dtxt) / dur_s
            if cps > float(cps_limit) * 1.18 and len(dtxt) > 14:
                _add('TRANS_015', dtxt, f'Tốc độ đọc {cps:.1f} CPS vượt ngưỡng {cps_limit:.0f}', status=ItemStatus.WARNING.value)

        return errors

    def validate_tts(self, src_clips: list, audio_clips: list, job_id: str = '',
                     video_id: str = '', track_id: str = 'A1', model: str = '') -> list:
        """Real file + PCM audio + timeline sync validation for every dubbed line (§07)."""
        errors = []
        aud_by_pair = {}
        for ac in (audio_clips or []):
            pk = str(ac.get('pair') or ac.get('id') or '')
            if pk:
                aud_by_pair[pk] = ac

        ordered_src = sorted(src_clips or [], key=lambda c: int(c.get('a', 0)))
        for idx, s in enumerate(ordered_src, 1):
            sid = str(s.get('id') or '')
            pk = str(s.get('pair') or sid)
            a, b = int(s.get('a', 0)), int(s.get('b', 0))
            target_dur = max(1, b - a)
            txt = str(s.get('dub') or s.get('text') or '').strip()
            ver = compute_text_version(txt, a, b)
            next_a = int(ordered_src[idx].get('a', 0)) if idx < len(ordered_src) else 0

            def _add(code, msg='', status=None, af=''):
                sev = status or ERROR_CATALOG[code][1]
                errors.append(AIErrorRecord(
                    job_id=job_id, video_id=video_id, track_id=track_id, subtitle_id=sid,
                    segment_id=pk, index_no=idx, start_ms=a, end_ms=b,
                    translated_text=txt, dub_text=txt, module='tts', model=model,
                    error_code=code, error_message=msg, status=sev,
                    input_version=ver, audio_file=af,
                ))

            if not txt:
                continue
            ac = aud_by_pair.get(pk)
            if ac is None:
                _add('TTS_018', f'Chưa có clip lồng tiếng cho câu #{idx}')
                continue
            if ac.get('obsolete'):
                _add('TTS_015', 'Phụ đề đã thay đổi — cần lồng tiếng lại câu này', status=ItemStatus.STALE.value, af=ac.get('file', ''))
                continue

            af = str(ac.get('file') or '').strip()
            if not af or not Path(af).is_file():
                _add('TTS_001', f'Không tìm thấy file audio: {Path(af).name if af else "(trống)"}', af=af)
                continue
            sz = Path(af).stat().st_size
            if sz == 0:
                _add('TTS_002', 'File âm thanh 0 byte', af=af)
                continue

            # Probe real WAV metrics when file is .wav
            if af.lower().endswith('.wav'):
                m = _read_wav_metrics(af)
                if not m['decodable']:
                    _add('TTS_003', 'File WAV bị hỏng hoặc không giải mã được', af=af)
                    continue
                if m['rms'] < 0.0025:
                    _add('TTS_005', f'Audio im lặng (RMS={m["rms"]:.4f})', af=af)
                    continue
                if m['peak'] >= 0.995:
                    _add('TTS_016', f'Âm thanh bị clipping (Peak={m["peak"]:.3f})', status=ItemStatus.WARNING.value, af=af)
                if len(txt) >= 12 and m['duration_ms'] < 250:
                    _add('TTS_006', f'Audio quá ngắn ({m["duration_ms"]} ms cho {len(txt)} ký tự)', status=ItemStatus.WARNING.value, af=af)
                if m['duration_ms'] > target_dur + 350:
                    _add('TTS_007', f'Audio ({m["duration_ms"]} ms) vượt phụ đề ({target_dur} ms)', status=ItemStatus.WARNING.value, af=af)
                ac_a = int(ac.get('a', a))
                if next_a > 0 and (ac_a + m['duration_ms']) > next_a + 120:
                    _add('TTS_008', f'Audio chồng sang câu kế tiếp ({fmt_tc(ac_a + m["duration_ms"])} > {fmt_tc(next_a)})', status=ItemStatus.WARNING.value, af=af)
                if abs(ac_a - a) > 250:
                    _add('TTS_009', f'Lệch mốc bắt đầu {ac_a - a:+d} ms so với phụ đề', status=ItemStatus.WARNING.value, af=af)
        return errors

    def validate_pre_export(self, project_m: dict, job_id: str = '') -> list:
        """Combined Pre-Export Quality Gate checking S1/S2/A1 integrity before render (§00)."""
        clips = project_m.get('clips', []) or []
        vid_id = compute_video_fingerprint(project_m.get('file', ''))
        s1 = [c for c in clips if c.get('k') == 'S1']
        s2 = [c for c in clips if c.get('k') == 'S2']
        a1 = [c for c in clips if c.get('k') == 'A1']
        errs = []
        if s1 and s2:
            errs.extend(self.validate_translation(s1, s2, job_id=job_id, video_id=vid_id))
        if (s2 or s1) and a1:
            errs.extend(self.validate_tts(s2 or s1, a1, job_id=job_id, video_id=vid_id))
        return errs

    @staticmethod
    def mark_downstream_stale(project_m: dict, edited_track: str, pair_id: str) -> int:
        """When S1 is edited -> mark matching S2 stale; when S2 is edited -> mark matching A1 stale (§17)."""
        if not pair_id:
            return 0
        target_track = 'S2' if edited_track == 'S1' else ('A1' if edited_track == 'S2' else '')
        if not target_track:
            return 0
        marked = 0
        for c in project_m.get('clips', []):
            if c.get('k') == target_track and (c.get('pair') == pair_id or c.get('id') == pair_id):
                c['obsolete'] = True
                marked += 1
        return marked


# ── SMART RETRY MANAGER (§06, §08, §09) ───────────────────────────────────────
class AIRetryManager:
    """Smart Retry Orchestrator:
    - Exponential/tiered backoff (1s -> 3s, max 2 retries by default)
    - Respects Retry-After headers
    - Stops immediately on non-retryable errors (Ollama down, missing model, quota=0)
    - 3-step Translation escalation (batch 15 -> failed group <=5 -> single line)
    - GPU OOM adaptive batch reduction & cache flush
    - Manual-edit conflict protection (never overwrites user edits made during retry)."""

    DEFAULT_BACKOFFS = (1.0, 3.0)

    def __init__(self, settings: dict = None):
        self.settings = settings or load_recovery_settings()

    @staticmethod
    def is_retryable_error(error_code: str, error_message: str) -> bool:
        info = ERROR_CATALOG.get(error_code)
        if info is not None and not info[2]:
            return False
        low = str(error_message or '').lower()
        return not any(p in low for p in NON_RETRYABLE_PATTERNS)

    @staticmethod
    def is_gpu_oom(error_message: str) -> bool:
        low = str(error_message or '').lower()
        return any(k in low for k in ('out of memory', 'cuda out of memory', 'vram', 'cublas_status_alloc_failed'))

    def run_with_retry(self, fn, error_code_fn=None, cancel_ev: threading.Event = None,
                       on_oom=None, sleep_fn=time.sleep):
        """Execute `fn(attempt)` with smart bounded retry. Returns (ok, result_or_exc, attempts)."""
        max_r = int(self.settings.get('max_retries', 2)) if self.settings.get('auto_retry_transient', True) else 0
        last_exc = None
        for attempt in range(max_r + 1):
            if cancel_ev and cancel_ev.is_set():
                return False, RuntimeError('CANCELLED'), attempt
            try:
                return True, fn(attempt), attempt
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                code = error_code_fn(exc) if error_code_fn else ''
                if self.is_gpu_oom(msg) and on_oom:
                    try:
                        on_oom()
                    except Exception:
                        pass
                if not self.is_retryable_error(code, msg) or attempt >= max_r:
                    return False, exc, attempt + 1
                delay = getattr(exc, 'retry_after', None)
                if delay is None:
                    delay = self.DEFAULT_BACKOFFS[min(attempt, len(self.DEFAULT_BACKOFFS) - 1)]
                delay = max(0.05, min(30.0, float(delay)))
                sleep_fn(delay)
        return False, last_exc, max_r + 1

    def retry_failed_translations(
        self,
        all_src_clips: list,
        failed_ids: list,
        translate_batch_fn,
        current_version_fn=None,
        expected_versions: dict = None,
        cancel_ev: threading.Event = None,
        on_progress=None,
        sleep_fn=time.sleep,
    ) -> dict:
        """3-Step Translation Recovery (§06):
        - NEVER re-translates already-succeeded lines.
        - Step 1: Group failed IDs into batches of <= 5 with ±5 context lines.
        - Step 2: Any still-failed IDs fall back to single-line calls.
        - Step 3: Conflict check via `current_version_fn` protects user manual edits (§17, Case 6).
        Returns {'succeeded': {id: text}, 'failed': {id: reason}, 'conflicts': [id]}."""
        src_by_id = {str(c.get('id')): c for c in all_src_clips}
        idx_by_id = {str(c.get('id')): i for i, c in enumerate(all_src_clips)}
        pending = [str(fid) for fid in failed_ids if str(fid) in src_by_id]
        succeeded = {}
        failed = {}
        conflicts = []
        done_cnt = 0
        total_cnt = len(pending)

        def _check_conflict(cid):
            if not current_version_fn or not expected_versions or cid not in expected_versions:
                return False
            return current_version_fn(cid) != expected_versions[cid]

        def _context_for(batch_ids):
            idxs = [idx_by_id[i] for i in batch_ids if i in idx_by_id]
            if not idxs:
                return []
            lo = max(0, min(idxs) - 5)
            hi = min(len(all_src_clips), max(idxs) + 6)
            return all_src_clips[lo:hi]

        # STEP 2 (§06): Groups of <= 5 failed items
        still_failed = []
        for pos in range(0, len(pending), 5):
            if cancel_ev and cancel_ev.is_set():
                break
            grp = pending[pos:pos + 5]
            batch_clips = [src_by_id[i] for i in grp]
            ctx = _context_for(grp)
            ok, res, _att = self.run_with_retry(
                lambda _a, b=batch_clips, cx=ctx: translate_batch_fn(b, cx),
                cancel_ev=cancel_ev, sleep_fn=sleep_fn,
            )
            res_map = res if (ok and isinstance(res, dict)) else {}
            err_msg = '' if ok else str(res)
            for cid in grp:
                if _check_conflict(cid):
                    conflicts.append(cid)
                    done_cnt += 1
                    continue
                val = str(res_map.get(cid) or '').strip()
                if val:
                    succeeded[cid] = val
                    done_cnt += 1
                else:
                    still_failed.append((cid, err_msg or 'Thiếu kết quả trong nhóm 5 câu'))
            if on_progress:
                on_progress(done_cnt, total_cnt, len(succeeded), len(still_failed))

        # STEP 3 (§06): Single-line fallback for any remaining failed items
        for cid, prev_err in still_failed:
            if cancel_ev and cancel_ev.is_set():
                failed[cid] = 'Đã hủy'
                continue
            if _check_conflict(cid):
                conflicts.append(cid)
                continue
            if not self.is_retryable_error('', prev_err):
                failed[cid] = prev_err
                done_cnt += 1
                if on_progress:
                    on_progress(done_cnt, total_cnt, len(succeeded), len(failed))
                continue
            ctx = _context_for([cid])
            ok, res, _att = self.run_with_retry(
                lambda _a, c=src_by_id[cid], cx=ctx: translate_batch_fn([c], cx),
                cancel_ev=cancel_ev, sleep_fn=sleep_fn,
            )
            val = str(res.get(cid) or '').strip() if (ok and isinstance(res, dict)) else ''
            if val:
                if _check_conflict(cid):
                    conflicts.append(cid)
                else:
                    succeeded[cid] = val
            else:
                failed[cid] = str(res) if not ok else (prev_err or 'Model không trả về bản dịch hợp lệ')
            done_cnt += 1
            if on_progress:
                on_progress(done_cnt, total_cnt, len(succeeded), len(failed))

        return {'succeeded': succeeded, 'failed': failed, 'conflicts': conflicts}


# ── CENTRALIZED ERROR MANAGER & JOB MANAGER (§02, §14, §15) ──────────────────
class AIErrorManager:
    """Per-session centralized error store indexed by (track_id, subtitle_id) for O(1) Timeline rendering."""

    def __init__(self):
        self._lock = threading.Lock()
        self.records: list[AIErrorRecord] = []
        self._by_track_clip: dict[tuple, AIErrorRecord] = {}
        self._by_track_segments: dict[str, list[AIErrorRecord]] = {}
        self.jobs: dict[str, AIJobSummary] = {}

    def clear_session(self):
        with self._lock:
            self.records.clear()
            self._by_track_clip.clear()
            self._by_track_segments.clear()
            self.jobs.clear()

    def replace_module_errors(self, module: str, new_records: list[AIErrorRecord], summary: AIJobSummary = None):
        with self._lock:
            self.records = [r for r in self.records if r.module != module]
            self.records.extend(new_records)
            if summary is not None:
                self.jobs[summary.job_id] = summary
            self._rebuild_index_locked()

    def update_record_status(self, subtitle_id: str, module: str, new_status: str,
                             error_message: str = None, new_result: str = None):
        with self._lock:
            for r in self.records:
                if r.module == module and (r.subtitle_id == subtitle_id or r.segment_id == subtitle_id):
                    r.status = new_status
                    if error_message is not None:
                        r.error_message = sanitize_log_text(error_message)
                    if new_result is not None:
                        if module == 'translate':
                            r.translated_text = new_result
                        elif module == 'tts':
                            r.dub_text = new_result
                        else:
                            r.source_text = new_result
                    if new_status == ItemStatus.RETRYING.value:
                        r.retry_count += 1
            self._rebuild_index_locked()

    def _rebuild_index_locked(self):
        self._by_track_clip.clear()
        self._by_track_segments.clear()
        for r in self.records:
            if r.status in (ItemStatus.SUCCESS.value, ItemStatus.SKIPPED.value):
                continue
            if r.subtitle_id:
                self._by_track_clip[(r.track_id, r.subtitle_id)] = r
                if r.segment_id:
                    self._by_track_clip[(r.track_id, r.segment_id)] = r
            else:
                self._by_track_segments.setdefault(r.track_id, []).append(r)

    def get_clip_issue(self, track_id: str, clip_id: str, pair_id: str = ''):
        with self._lock:
            hit = self._by_track_clip.get((track_id, str(clip_id)))
            if hit is None and pair_id:
                hit = self._by_track_clip.get((track_id, str(pair_id)))
            return hit

    def get_track_markers(self, track_id: str) -> list:
        with self._lock:
            return list(self._by_track_segments.get(track_id, []))

    def active_counts(self, module: str = None) -> dict:
        with self._lock:
            recs = [r for r in self.records if (module is None or r.module == module)]
            return {
                'total': len(recs),
                'failed': sum(1 for r in recs if r.status == ItemStatus.FAILED.value),
                'warning': sum(1 for r in recs if r.status in (ItemStatus.WARNING.value, ItemStatus.STALE.value)),
                'retrying': sum(1 for r in recs if r.status == ItemStatus.RETRYING.value),
                'success': sum(1 for r in recs if r.status == ItemStatus.SUCCESS.value),
            }

    def export_json(self, dest_path: str):
        with self._lock:
            payload = {
                'exported_at': datetime.now().isoformat(timespec='seconds'),
                'jobs': [asdict(j) for j in self.jobs.values()],
                'records': [r.to_dict() for r in self.records],
            }
        Path(dest_path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')

    def export_csv(self, dest_path: str):
        cols = [
            'index_no', 'module', 'track_id', 'subtitle_id', 'start_ms', 'end_ms',
            'error_code', 'status', 'retry_count', 'error_message', 'suggestion',
            'source_text', 'translated_text', 'model', 'occurred_at',
        ]
        with self._lock:
            rows = [r.to_dict() for r in self.records]
        with open(dest_path, 'w', encoding='utf-8-sig', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=cols, extrasaction='ignore')
            w.writeheader()
            w.writerows(rows)


class AIJobManager:
    """Top-level coordinator attached to Studio (`ui.ai_recovery`):
    connects Validator, ErrorManager, RetryManager, CheckpointManager, Timeline markers & Bell."""

    def __init__(self, ui=None, db_path: Path = None):
        self.ui = ui
        self.settings = load_recovery_settings()
        self.checkpoints = AICheckpointManager(db_path=db_path)
        self.validator = AIResultValidator()
        self.errors = AIErrorManager()
        self.retry = AIRetryManager(self.settings)

    def reload_settings(self):
        self.settings = load_recovery_settings()
        self.retry.settings = self.settings
        return self.settings

    def new_job_id(self, module: str) -> str:
        return f'{module}_{uuid.uuid4().hex[:8]}'

    def reset_for_workspace(self, old_video_path: str = ''):
        """Called by workspace_reset.py when user deletes video (§16, Case 7)."""
        if old_video_path:
            self.checkpoints.clear_for_video(compute_video_fingerprint(old_video_path))
        self.errors.clear_session()

    def audit_after_task(self, module: str, total_items: int, model: str = '', elapsed_s: float = 0.0,
                         track_id: str = '', extra_errors: list = None, open_dialog: bool = None) -> AIJobSummary:
        """Run quality audit after STT/OCR/Translate/TTS, update Timeline markers, Bell & Checkpoint."""
        ui = self.ui
        m = getattr(ui, 'm', {}) if ui is not None else {}
        vfile = m.get('file', '')
        vid_id = compute_video_fingerprint(vfile)
        vname = Path(vfile).name if vfile else ''
        jid = self.new_job_id(module)

        found = list(extra_errors or [])
        clips = m.get('clips', []) or []
        if module == 'stt' and self.settings.get('auto_check_stt', True):
            trk = track_id or 'S1'
            s_clips = [c for c in clips if c.get('k') == trk]
            found.extend(self.validator.validate_stt(
                s_clips, int(m.get('dur') or 0), job_id=jid, video_id=vid_id,
                track_id=trk, model=model, audio_wav=m.get('audio', ''),
            ))
        elif module == 'translate' and self.settings.get('auto_check_translate', True):
            s1 = [c for c in clips if c.get('k') == 'S1']
            s2 = [c for c in clips if c.get('k') == (track_id or 'S2')]
            found.extend(self.validator.validate_translation(
                s1, s2, job_id=jid, video_id=vid_id, track_id=track_id or 'S2', model=model,
            ))
        elif module == 'tts' and self.settings.get('auto_check_tts', True):
            s_ref = [c for c in clips if c.get('k') == 'S2'] or [c for c in clips if c.get('k') == 'S1']
            a1 = [c for c in clips if c.get('k') == (track_id or 'A1')]
            found.extend(self.validator.validate_tts(
                s_ref, a1, job_id=jid, video_id=vid_id, track_id=track_id or 'A1', model=model,
            ))
        elif module == 'export':
            found.extend(self.validator.validate_pre_export(m, job_id=jid))

        for r in found:
            if not r.job_id:
                r.job_id = jid
            if not r.video_id:
                r.video_id = vid_id

        n_fail = sum(1 for r in found if r.status == ItemStatus.FAILED.value)
        n_warn = sum(1 for r in found if r.status in (ItemStatus.WARNING.value, ItemStatus.STALE.value))
        tot = max(int(total_items or 0), n_fail + n_warn)
        n_ok = max(0, tot - n_fail)
        st = ItemStatus.FAILED.value if n_fail > 0 else (ItemStatus.WARNING.value if n_warn > 0 else ItemStatus.SUCCESS.value)

        summary = AIJobSummary(
            job_id=jid, module=module, video_name=vname, video_id=vid_id,
            track_id=track_id, model=model, total_items=tot, processed_items=tot,
            success_count=n_ok, failed_count=n_fail, warning_count=n_warn,
            elapsed_s=round(float(elapsed_s or 0.0), 2), status=st,
        )
        self.errors.replace_module_errors(module, found, summary)

        if self.settings.get('save_checkpoints', True) and vid_id:
            try:
                self.checkpoints.save_job(summary)
                for r in found:
                    self.checkpoints.save_item(
                        jid, r.subtitle_id or r.segment_id or f'item_{r.index_no}',
                        r.track_id, r.start_ms, r.end_ms, r.input_version,
                        r.status, None, r.error_code, r.error_message, r.retry_count,
                    )
            except Exception:
                pass

        # Single aggregated Bell notification per Job ID (§15)
        if ui is not None and self.settings.get('notify_bell', True) and hasattr(ui, 'bell') and ui.bell is not None:
            kind = 'Lỗi' if n_fail > 0 else ('Cảnh báo' if n_warn > 0 else 'Xong')
            try:
                ui.bell.post(kind, 'Kiểm tra kết quả AI', summary.headline_vi(), action='ai_recovery')
            except Exception:
                pass

        # Refresh Timeline markers cleanly without changing zoom or height (§14)
        if ui is not None and self.settings.get('mark_timeline_errors', True):
            try:
                if hasattr(ui, 'draw'):
                    ui.draw()
            except Exception:
                pass

        # Never auto-open AI Recovery dialog for translation (uses inline toast + Repair button badge §02)
        if module == 'translate' and open_dialog is None:
            should_open = False
        else:
            should_open = self.settings.get('show_dialog_on_errors', True) if open_dialog is None else bool(open_dialog)
        if ui is not None and should_open and (n_fail > 0):
            try:
                import ai_recovery_dialog
                ui.r.after(150, lambda: ai_recovery_dialog.open_recovery_dialog(ui, initial_module=module))
            except Exception:
                pass

        return summary
