from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

# ==============================================================================
# 01. HỒ SƠ QUY TRÌNH ĐỘNG CHO TOÀN BỘ CHỨC NĂNG (13 LOẠI TÁC VỤ)
# ==============================================================================
@dataclass(frozen=True)
class StageSpec:
    id: str
    label: str
    icon: str
    weight: float = 20.0  # tổng trọng số = 100


@dataclass(frozen=True)
class JobTypeProfile:
    job_type: str
    title: str
    icon: str
    default_unit: str
    stages: tuple[StageSpec, ...]


JOB_TYPE_PROFILES: dict[str, JobTypeProfile] = {
    "video_dubbing": JobTypeProfile(
        "video_dubbing",
        "Dịch & lồng tiếng AI",
        "mic",
        "câu",
        (
            StageSpec("extract_sub", "Tách phụ đề", "file_text", 20.0),
            StageSpec("translate", "Dịch", "languages", 20.0),
            StageSpec("tts", "Lồng tiếng", "audio_lines", 35.0),
            StageSpec("save_project", "Lưu dự án", "layers", 5.0),
            StageSpec("render", "Render", "play", 20.0),
        ),
    ),
    "translate_srt": JobTypeProfile(
        "translate_srt",
        "Dịch SRT đa ngôn ngữ",
        "languages",
        "câu",
        (
            StageSpec("read_sub", "Đọc phụ đề", "file_text", 10.0),
            StageSpec("context", "Phân tích ngữ cảnh", "sparkles", 15.0),
            StageSpec("translate", "Dịch nội dung", "languages", 55.0),
            StageSpec("qa", "Kiểm tra chất lượng", "check", 10.0),
            StageSpec("export_sub", "Xuất phụ đề", "download", 10.0),
        ),
    ),
    "download_video": JobTypeProfile(
        "download_video",
        "Tải video",
        "download",
        "MB",
        (
            StageSpec("parse_url", "Phân tích đường dẫn", "link", 10.0),
            StageSpec("probe", "Đọc thông tin video", "film_play", 10.0),
            StageSpec("download", "Tải dữ liệu", "download", 60.0),
            StageSpec("mux", "Ghép hình và âm thanh", "layers", 10.0),
            StageSpec("verify", "Kiểm tra file", "check", 10.0),
        ),
    ),
    "stt": JobTypeProfile(
        "stt",
        "Speech to Text (Nhận diện lời thoại)",
        "audio_lines",
        "giây",
        (
            StageSpec("analyze", "Phân tích âm thanh", "audio_lines", 15.0),
            StageSpec("load_model", "Nạp model", "cpu", 15.0),
            StageSpec("transcribe", "Nhận diện lời thoại", "mic", 45.0),
            StageSpec("align", "Căn chỉnh thời gian", "clock", 15.0),
            StageSpec("export_txt", "Xuất văn bản", "file_text", 10.0),
        ),
    ),
    "tts": JobTypeProfile(
        "tts",
        "Text to Speech (Tạo giọng đọc AI)",
        "mic",
        "câu",
        (
            StageSpec("parse_text", "Phân tích văn bản", "file_text", 10.0),
            StageSpec("normalize", "Chuẩn hóa nội dung", "sparkles", 10.0),
            StageSpec("synthesize", "Tạo giọng đọc", "mic", 55.0),
            StageSpec("post_audio", "Xử lý âm thanh", "audio_lines", 15.0),
            StageSpec("export_audio", "Xuất file", "download", 10.0),
        ),
    ),
    "voice_clone": JobTypeProfile(
        "voice_clone",
        "Clone giọng AI",
        "mic",
        "bước",
        (
            StageSpec("check_sample", "Kiểm tra mẫu giọng", "audio_lines", 20.0),
            StageSpec("preprocess", "Tiền xử lý âm thanh", "sliders", 20.0),
            StageSpec("extract_feat", "Phân tích đặc trưng", "sparkles", 25.0),
            StageSpec("preview", "Tạo giọng thử", "play", 20.0),
            StageSpec("save_lib", "Lưu thư viện", "layers", 15.0),
        ),
    ),
    "merge_video": JobTypeProfile(
        "merge_video",
        "Ghép video dài",
        "film_merge",
        "tập",
        (
            StageSpec("probe", "Phân tích video", "film_play", 15.0),
            StageSpec("compat", "Kiểm tra tương thích", "check", 15.0),
            StageSpec("normalize", "Chuẩn hóa thông số", "sliders", 20.0),
            StageSpec("concat", "Ghép video", "film_merge", 40.0),
            StageSpec("verify", "Kiểm tra đầu ra", "play", 10.0),
        ),
    ),
    "cut_video": JobTypeProfile(
        "cut_video",
        "Cắt video",
        "scissors",
        "đoạn",
        (
            StageSpec("read_vid", "Đọc video", "film_play", 15.0),
            StageSpec("mark_cuts", "Xác định điểm cắt", "scissors", 15.0),
            StageSpec("split", "Cắt phân đoạn", "scissors", 40.0),
            StageSpec("export", "Xuất từng đoạn", "download", 20.0),
            StageSpec("verify", "Kiểm tra kết quả", "check", 10.0),
        ),
    ),
    "short_clip_seo": JobTypeProfile(
        "short_clip_seo",
        "Cắt tập ngắn & SEO",
        "sparkles",
        "tập",
        (
            StageSpec("analyze", "Phân tích nội dung", "sparkles", 20.0),
            StageSpec("detect_scenes", "Xác định phân cảnh", "film_play", 20.0),
            StageSpec("slice", "Chia tập", "scissors", 30.0),
            StageSpec("seo", "Tạo nội dung SEO", "file_text", 15.0),
            StageSpec("export", "Xuất kết quả", "download", 15.0),
        ),
    ),
    "download_model": JobTypeProfile(
        "download_model",
        "Tải & cập nhật Model AI",
        "download",
        "MB",
        (
            StageSpec("check_ver", "Kiểm tra phiên bản", "refresh", 10.0),
            StageSpec("check_disk", "Kiểm tra dung lượng", "hard_drive", 10.0),
            StageSpec("download", "Tải model", "download", 60.0),
            StageSpec("verify", "Xác minh dữ liệu", "check", 10.0),
            StageSpec("smoke_init", "Khởi tạo kiểm thử", "sparkles", 10.0),
        ),
    ),
    "audio_separate": JobTypeProfile(
        "audio_separate",
        "Tách giọng & nhạc nền AI",
        "audio_lines",
        "giây",
        (
            StageSpec("extract_wav", "Trích âm thanh", "audio_lines", 15.0),
            StageSpec("load_model", "Nạp model UVR/MDX", "cpu", 15.0),
            StageSpec("separate", "Tách giọng & nhạc nền", "sparkles", 55.0),
            StageSpec("export", "Xuất file tách", "download", 15.0),
        ),
    ),
    "ocr_subtitle": JobTypeProfile(
        "ocr_subtitle",
        "Tách phụ đề & OCR",
        "file_text",
        "khung hình",
        (
            StageSpec("read_vid", "Đọc video", "film_play", 15.0),
            StageSpec("detect_box", "Nhận diện vùng chữ", "sparkles", 25.0),
            StageSpec("ocr", "Nhận diện ký tự OCR", "file_text", 45.0),
            StageSpec("export_srt", "Xuất file SRT", "download", 15.0),
        ),
    ),
    "render_video": JobTypeProfile(
        "render_video",
        "Render video",
        "play",
        "khung hình",
        (
            StageSpec("prepare", "Chuẩn bị Timeline", "layers", 15.0),
            StageSpec("mix_audio", "Trộn âm thanh", "audio_lines", 20.0),
            StageSpec("encode", "Mã hóa video (Encode)", "play", 55.0),
            StageSpec("verify", "Kiểm tra đầu ra", "check", 10.0),
        ),
    ),
}

STATUS_LABELS_VI: dict[str, tuple[str, str]] = {
    "initializing": ("Đang chuẩn bị", "#9554F5"),
    "running": ("Đang chạy", "#36E6A1"),
    "waiting": ("Đang chờ", "#B5AFC6"),
    "loading_model": ("Đang tải model", "#9554F5"),
    "connecting": ("Đang kết nối", "#22D3EE"),
    "retrying": ("Đang thử lại", "#FFB547"),
    "paused": ("Đã tạm dừng", "#FFB547"),
    "completed": ("Đã hoàn thành", "#36E6A1"),
    "failed": ("Phát sinh lỗi", "#FF626E"),
    "cancelled": ("Đã hủy", "#B5AFC6"),
}

_SECRET_MASK_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z\-_]{20,}"),
    re.compile(r"sk-[0-9A-Za-z\-_]{16,}"),
    re.compile(r"gsk_[0-9A-Za-z\-_]{16,}"),
    re.compile(r"(?i)(bearer\s+)[0-9A-Za-z\-._~+/]+=*"),
    re.compile(r"(?i)(api[_-]?key|password|token)\s*[:=]\s*[^\s,;]+"),
)


def sanitize_log_text(text: str) -> str:
    """Che kín tuyệt đối API Key, mật khẩu và token trước khi đưa vào Nhật ký hoạt động."""
    out = str(text or "")
    for pat in _SECRET_MASK_PATTERNS:
        out = pat.sub("[***ĐÃ ẨN BÍ MẬT***]", out)
    return out


# ==============================================================================
# 02. ETA ESTIMATOR & ACTIVITY LOG MANAGER
# ==============================================================================
class ETAEstimator:
    """Ước tính thời gian còn lại dựa trên tiến độ thực tế (không tăng giả bằng timer)."""

    def __init__(self) -> None:
        self._start_ts: float = time.monotonic()
        self._paused_accum: float = 0.0
        self._pause_started: float | None = None

    def reset(self) -> None:
        self._start_ts = time.monotonic()
        self._paused_accum = 0.0
        self._pause_started = None

    def pause(self) -> None:
        if self._pause_started is None:
            self._pause_started = time.monotonic()

    def resume(self) -> None:
        if self._pause_started is not None:
            self._paused_accum += max(0.0, time.monotonic() - self._pause_started)
            self._pause_started = None

    def elapsed_seconds(self) -> int:
        now = self._pause_started if self._pause_started is not None else time.monotonic()
        return max(0, int(now - self._start_ts - self._paused_accum))

    def estimate_remaining_seconds(self, total_progress: float) -> int | None:
        elapsed = self.elapsed_seconds()
        pct = float(total_progress)
        if elapsed < 2 or pct < 2.0:
            return None
        if pct >= 100.0:
            return 0
        rem = elapsed * (100.0 - pct) / max(1.0, pct)
        return max(0, int(round(rem)))


def format_mmss(seconds: int | None) -> str:
    if seconds is None:
        return "Đang ước tính..."
    s = max(0, int(seconds))
    h = s // 3600
    m = (s % 3600) // 60
    sec = s % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{sec:02d}"
    return f"{m:02d}:{sec:02d}"


@dataclass
class ActivityLogEntry:
    timestamp: str
    level: str  # "INFO" | "SUCCESS" | "WARNING" | "ERROR" | "PROCESSING"
    message: str


class ActivityLogManager:
    """Quản lý nhật ký hoạt động có phân loại màu và lọc bí mật."""

    def __init__(self, max_entries: int = 1000) -> None:
        self._max = max_entries
        self._entries: list[ActivityLogEntry] = []
        self._lock = threading.Lock()

    def add(self, level: str, message: str) -> ActivityLogEntry:
        entry = ActivityLogEntry(
            timestamp=datetime.now().strftime("%H:%M:%S"),
            level=level.upper(),
            message=sanitize_log_text(message),
        )
        with self._lock:
            self._entries.append(entry)
            if len(self._entries) > self._max:
                self._entries.pop(0)
        return entry

    def entries(self, search: str = "") -> list[ActivityLogEntry]:
        q = (search or "").strip().lower()
        with self._lock:
            if not q:
                return list(self._entries)
            return [e for e in self._entries if q in e.message.lower() or q in e.level.lower()]

    def export_text(self) -> str:
        with self._lock:
            return "\n".join(f"[{e.timestamp}] [{e.level}] {e.message}" for e in self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


# ==============================================================================
# 03. TRẠNG THÁI CHUẨN HÓA & PROCESSING CONTROLLER TẬP TRUNG
# ==============================================================================
@dataclass
class ProcessingJobState:
    job_id: str
    job_type: str = "video_dubbing"
    filename: str = ""
    queue_index: int = 1
    queue_total: int = 1
    stage: str = ""
    stage_index: int = 0
    stage_title: str = ""
    stage_progress: int = 0
    total_progress: int = 0
    completed_items: int = 0
    total_items: int = 0
    unit_label: str = "câu"
    model: str = ""
    provider: str = ""
    device: str = "Local"
    status: str = "initializing"  # initializing|running|paused|retrying|failed|completed|cancelled
    elapsed_seconds: int = 0
    remaining_seconds: int | None = None
    thumbnail_path: str = ""
    duration_text: str = ""
    output_path: str = ""
    error_message: str = ""
    stage_states: list[str] = field(default_factory=list)  # pending|running|done|paused|failed|skipped
    perf_metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ProcessingController:
    """Nguồn chân lý duy nhất cho mọi tiến trình xử lý của Demo98 VietSub (chống trùng job & chống callback cũ)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: ProcessingJobState | None = None
        self.eta = ETAEstimator()
        self.logs = ActivityLogManager()

    @property
    def current_state(self) -> ProcessingJobState | None:
        with self._lock:
            return self._current

    def get_profile(self, job_type: str) -> JobTypeProfile:
        return JOB_TYPE_PROFILES.get(job_type, JOB_TYPE_PROFILES["video_dubbing"])

    def start_job(
        self,
        *,
        job_type: str,
        filename: str,
        queue_index: int = 1,
        queue_total: int = 1,
        model: str = "",
        provider: str = "",
        device: str = "Local",
        thumbnail_path: str = "",
        duration_text: str = "",
        job_id: str | None = None,
    ) -> ProcessingJobState:
        prof = self.get_profile(job_type)
        jid = job_id or f"JOB_{uuid.uuid4().hex[:8].upper()}"
        st = ProcessingJobState(
            job_id=jid,
            job_type=prof.job_type,
            filename=filename,
            queue_index=max(1, int(queue_index)),
            queue_total=max(1, int(queue_total)),
            stage=prof.stages[0].id,
            stage_index=0,
            stage_title=prof.stages[0].label,
            stage_progress=0,
            total_progress=0,
            unit_label=prof.default_unit,
            model=model,
            provider=provider,
            device=device,
            status="initializing",
            thumbnail_path=thumbnail_path,
            duration_text=duration_text,
            stage_states=["pending"] * len(prof.stages),
        )
        with self._lock:
            self._current = st
            self.eta.reset()
            self.logs.clear()
            self.logs.add("INFO", f"Khởi tạo tác vụ [{jid}] {prof.title} — {filename}")
        return st

    def update_stage(
        self,
        job_id: str,
        *,
        stage_index: int,
        stage_status: str = "running",  # running|done|failed|skipped|paused
        stage_progress: int = 0,
        completed_items: int | None = None,
        total_items: int | None = None,
        stage_title: str | None = None,
        model: str | None = None,
        provider: str | None = None,
        device: str | None = None,
        log_message: str = "",
    ) -> ProcessingJobState | None:
        with self._lock:
            st = self._current
            if st is None or st.job_id != job_id:
                return None  # Bỏ qua callback cũ từ video/job trước!
            prof = self.get_profile(st.job_type)
            idx = max(0, min(len(prof.stages) - 1, int(stage_index)))
            st.stage_index = idx
            st.stage = prof.stages[idx].id
            st.stage_title = stage_title or prof.stages[idx].label
            st.stage_progress = max(0, min(100, int(stage_progress)))
            if completed_items is not None:
                st.completed_items = max(0, int(completed_items))
            if total_items is not None:
                st.total_items = max(0, int(total_items))
            if model:
                st.model = model
            if provider:
                st.provider = provider
            if device:
                st.device = device

            for i in range(idx):
                if st.stage_states[i] in ("pending", "running"):
                    st.stage_states[i] = "done"
            st.stage_states[idx] = stage_status

            # Tính tổng % theo trọng số thực tế của từng công đoạn (chỉ đạt 100% khi hoàn tất thực sự!)
            total_w = sum(s.weight for s in prof.stages) or 100.0
            earned = 0.0
            for i, s_spec in enumerate(prof.stages):
                s_st = st.stage_states[i]
                if s_st in ("done", "skipped"):
                    earned += s_spec.weight
                elif i == idx and s_st in ("running", "paused"):
                    earned += s_spec.weight * (st.stage_progress / 100.0)
            calc_pct = int(round(earned * 100.0 / total_w))
            if st.status != "completed":
                calc_pct = min(99, calc_pct)
            st.total_progress = max(0, min(100, calc_pct))
            if stage_status == "running" and st.status in ("initializing", "retrying", "paused"):
                st.status = "running"
            elif stage_status == "failed":
                st.status = "failed"

            st.elapsed_seconds = self.eta.elapsed_seconds()
            st.remaining_seconds = self.eta.estimate_remaining_seconds(st.total_progress)
            if log_message:
                lvl = "ERROR" if stage_status == "failed" else ("SUCCESS" if stage_status == "done" else "PROCESSING")
                self.logs.add(lvl, log_message)
            return st

    def set_status(self, job_id: str, status: str, *, message: str = "", output_path: str = "", error_message: str = "") -> ProcessingJobState | None:
        with self._lock:
            st = self._current
            if st is None or st.job_id != job_id:
                return None
            st.status = status
            if status == "paused":
                self.eta.pause()
                if 0 <= st.stage_index < len(st.stage_states):
                    st.stage_states[st.stage_index] = "paused"
            elif status == "running":
                self.eta.resume()
                if 0 <= st.stage_index < len(st.stage_states):
                    st.stage_states[st.stage_index] = "running"
            elif status == "completed":
                st.stage_states = ["done"] * len(st.stage_states)
                st.stage_progress = 100
                st.total_progress = 100
                st.remaining_seconds = 0
                if output_path:
                    st.output_path = output_path
            elif status == "failed":
                if 0 <= st.stage_index < len(st.stage_states):
                    st.stage_states[st.stage_index] = "failed"
                st.error_message = error_message or message
            st.elapsed_seconds = self.eta.elapsed_seconds()
            if message:
                lvl = "SUCCESS" if status == "completed" else ("ERROR" if status == "failed" else ("WARNING" if status in ("paused", "retrying", "cancelled") else "INFO"))
                self.logs.add(lvl, message)
            return st
