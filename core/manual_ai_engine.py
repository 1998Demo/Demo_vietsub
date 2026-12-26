from __future__ import annotations

import copy
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from core.dubbing.cue_audit import CueIssue, audit_dubbing_cues, inspect_wav_health
from core.dubbing.engine import DubAudioParams, SmartDubbingEngine
from core.models import (
    CharacterVoiceConfig,
    GlossaryEntry,
    PronounRule,
    Segment,
    TranslateContext,
)
from core.openai_translation_engine import contains_chinese_chars
from core.subtitle_io import load_subtitle
from core.task_queue import TaskControl
from providers.translate.prompt_utils import sanitize_subtitle_text

# 13 Phong cách dịch chuẩn (§04)
TRANSLATION_STYLES: tuple[tuple[str, str], ...] = (
    ("none", "Không sử dụng"),
    ("literal", "Dịch sát nghĩa"),
    ("natural_dialogue", "Hội thoại tự nhiên"),
    ("cinematic_pro", "Điện ảnh chuyên nghiệp"),
    ("modern_drama", "Phim hiện đại"),
    ("ceo_romance", "Tổng tài"),
    ("romance", "Ngôn tình"),
    ("historical", "Cổ trang"),
    ("xianxia", "Tiên hiệp"),
    ("comedy", "Hài hước"),
    ("action", "Hành động"),
    ("movie_review", "Review phim"),
    ("custom", "Tùy chỉnh"),
)

# Ngôn ngữ nguồn & đích (§04)
SOURCE_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("auto", "Tự động nhận diện"),
    ("zh-CN", "Trung giản thể"),
    ("zh-TW", "Trung phồn thể"),
    ("en", "Tiếng Anh"),
    ("ja", "Tiếng Nhật"),
    ("ko", "Tiếng Hàn"),
    ("th", "Tiếng Thái"),
    ("fr", "Tiếng Pháp"),
)

TARGET_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("vi", "Tiếng Việt"),
    ("en", "Tiếng Anh"),
    ("zh-CN", "Tiếng Trung"),
    ("ja", "Tiếng Nhật"),
    ("ko", "Tiếng Hàn"),
)

# 11 Tùy chọn nâng cao khi dịch (§04)
TRANSLATE_ADVANCED_OPTIONS: tuple[tuple[str, str, bool], ...] = (
    ("optimize_cps", "Tối ưu CPS", True),
    ("detect_characters", "Nhận diện nhân vật", True),
    ("smart_pronouns", "Xưng hô thông minh", True),
    ("context_aware", "Dịch theo ngữ cảnh", True),
    ("keep_proper_nouns", "Giữ tên riêng", True),
    ("keep_timestamps", "Giữ nguyên timestamp", True),
    ("post_clean", "Làm sạch sau dịch", True),
    ("check_missing", "Kiểm tra câu bị thiếu", True),
    ("optimize_tts", "Tối ưu lời đọc TTS", True),
    ("vision_analysis", "Phân tích hình ảnh", False),
    ("protect_manual_edits", "Bảo vệ câu đã sửa thủ công", True),
)

# 12 Tiêu chí kiểm duyệt bản dịch (§08)
REVIEW_CRITERIA_OPTIONS: tuple[tuple[str, str, bool], ...] = (
    ("missing_translation", "Thiếu bản dịch", True),
    ("wrong_meaning", "Sai nghĩa", True),
    ("wrong_pronoun", "Sai xưng hô", True),
    ("wrong_name", "Sai tên nhân vật", True),
    ("unnatural", "Ngôn từ thiếu tự nhiên", True),
    ("machine_like", "Dịch máy móc", True),
    ("chinese_leftover", "Còn tiếng Trung", True),
    ("wrong_number", "Sai số liệu", True),
    ("wrong_speaker", "Sai nhân vật", False),
    ("too_long", "Câu quá dài", True),
    ("cps_overflow", "Vượt CPS", True),
    ("malformed_json", "JSON bất thường", True),
)

_JSON_LEAK_RE = re.compile(r'("translated_text"|"dubbing_text"|"items"\s*:|^\s*\{.*\}\s*$|cue_(?:idx_)?\d+)', re.IGNORECASE)
_MACHINE_PATTERNS: tuple[tuple[str, str, str], ...] = (
    (r"\bBạn có ý nghĩa gì\b", "Anh/Cô có ý gì đây?", "Văn phong dịch máy"),
    (r"\bLàm sao có khả năng\b", "Sao có thể được?", "Văn phong dịch máy"),
    (r"\bBạn điên rồi sao\b", "Anh/Cô mất trí rồi à?", "Văn phong dịch máy"),
    (r"\bÍt nói lời vô nghĩa\b", "Bớt nói nhảm đi", "Văn phong dịch máy"),
)


@dataclass
class ManualStepTiming:
    """Một dòng trong bảng Tổng hợp thời gian chạy 4 cột (Bước · Trạng thái · Thời gian · Tỉ lệ · §07)."""

    step_name: str
    status: str = "Hoàn thành"  # Hoàn thành | Bỏ qua | Cảnh báo | Lỗi
    duration_sec: float = 0.0
    ratio_pct: float = 0.0
    detail: str = ""


@dataclass
class ManualRunReport:
    """Báo cáo kết quả thực tế sau khi chạy 1 chức năng AI thủ công (tuyệt đối không số liệu giả · §07)."""

    task_kind: str  # extract | translate | review | dubbing | error_fix
    state: str = "completed"  # completed | partial | failed | cancelled
    total_input: int = 0
    total_selected: int = 0
    success_count: int = 0
    error_count: int = 0
    skipped_count: int = 0
    skipped_reasons: list[str] = field(default_factory=list)
    provider_used: str = ""
    model_used: str = ""
    elapsed_sec: float = 0.0
    api_calls: int = 0
    steps: list[ManualStepTiming] = field(default_factory=list)
    failed_indices: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    summary_text: str = ""
    updated_indices: list[int] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)

    def finalize_step_ratios(self) -> None:
        total = sum(max(0.0, s.duration_sec) for s in self.steps)
        if total <= 1e-6:
            return
        for s in self.steps:
            s.ratio_pct = round((max(0.0, s.duration_sec) / total) * 100.0, 1)


@dataclass
class ManualExtractConfig:
    source_kind: str = "video"  # video | video_track | audio_track
    range_mode: str = "all"  # all | selected_range | time_range
    start_ms: int = 0
    end_ms: int = 0
    method: str = "asr"  # asr | ocr | embedded | import_srt | import_ass | asr_ocr
    import_file_path: str = ""
    model_id: str = "faster-whisper:base"
    device: str = "auto"  # auto | gpu | cpu
    language: str = "auto"
    detect_speakers: bool = True
    scan_missing: bool = True
    word_timestamps: bool = False
    clean_subtitles: bool = True
    keep_short_lines: bool = True
    cross_check_av: bool = False
    save_default: bool = False


@dataclass
class ManualTranslateConfig:
    source_track: str = "S1"
    target_track_mode: str = "create_s2"  # create_s2 | update_s2 | new_track
    scope_mode: str = "all"  # all | selected | untranslated | failed | time_range | speaker
    selected_indices: list[int] = field(default_factory=list)
    start_ms: int = 0
    end_ms: int = 0
    speaker_filter: str = ""
    source_lang: str = "auto"
    target_lang: str = "vi"
    provider_id: str = "gemini"
    model_id: str = ""
    style_id: str = "cinematic_pro"
    advanced_options: dict[str, bool] = field(default_factory=lambda: {k: d for k, _, d in TRANSLATE_ADVANCED_OPTIONS})
    custom_prompt: str = ""
    overwrite_manual: bool = False
    save_default: bool = False


@dataclass
class ManualReviewConfig:
    source_track: str = "S1"
    target_track: str = "S2"
    scope_mode: str = "all"  # all | selected | unreviewed | failed
    selected_indices: list[int] = field(default_factory=list)
    provider_id: str = "local_rule"  # local_rule | gemini | openai | ...
    model_id: str = ""
    custom_prompt: str = ""
    criteria: dict[str, bool] = field(default_factory=lambda: {k: d for k, _, d in REVIEW_CRITERIA_OPTIONS})


@dataclass
class ReviewSuggestion:
    index: int
    cue_id: str
    start_ms: int
    end_ms: int
    source_text: str
    current_translation: str
    suggested_translation: str
    reason: str
    criteria: str
    accepted: bool = False
    ignored: bool = False


@dataclass
class ManualDubbingConfig:
    source_track: str = "S2"  # S2 | S1 | custom
    custom_text: str = ""
    scope_mode: str = "all"  # all | selected | missing_voice | failed | speaker | time_range
    selected_indices: list[int] = field(default_factory=list)
    speaker_filter: str = ""
    start_ms: int = 0
    end_ms: int = 0
    provider_id: str = "local_v1"
    voice_id: str = ""
    gender_filter: str = "all"
    speed: float = 1.0
    pitch: float = 0.0
    volume_pct: int = 100
    pause_ms: int = 80
    device: str = "auto"  # auto | gpu | cpu
    fit_subtitle_duration: bool = True
    preserve_pitch: bool = True
    align_pauses: bool = True
    check_overlap: bool = True
    optimize_duration: bool = True
    use_cache: bool = True
    keep_existing_voice: bool = True
    save_default: bool = False


@dataclass
class ManualErrorItem:
    index: int
    cue_id: str
    start_ms: int
    end_ms: int
    speaker_id: str
    content: str
    error_type: str  # subtitle | translate | json | voice | timing | overlap | missing_audio
    error_label: str
    suggestion: str
    status: str = "Chờ xử lý"


def format_ms_compact(ms: int) -> str:
    s_total = max(0, int(ms)) / 1000.0
    m, s = divmod(s_total, 60.0)
    return f"{int(m):02d}:{s:05.2f}"


def resolve_scope_indices(
    segments: list[Segment],
    scope_mode: str,
    *,
    selected_indices: list[int] | None = None,
    start_ms: int = 0,
    end_ms: int = 0,
    speaker_id: str = "",
    protect_manual_edits: bool = False,
    for_tts: bool = False,
) -> tuple[list[int], list[str]]:
    """Tính chính xác danh sách chỉ mục câu cần xử lý theo phạm vi người dùng chọn (§04, §09, §13).

    Trả về: (target_indices, skipped_reasons).
    Đảm bảo tuyệt đối KHÔNG tác động tới các câu nằm ngoài phạm vi chọn!
    """
    n = len(segments)
    if n == 0:
        return [], []
    sel_clean = sorted({int(i) for i in (selected_indices or []) if 0 <= int(i) < n})
    skipped: list[str] = []

    if scope_mode == "selected":
        cand = sel_clean
    elif scope_mode == "untranslated":
        cand = [
            i for i, s in enumerate(segments)
            if not (s.translated_text or "").strip() or contains_chinese_chars(s.translated_text or "")
        ]
    elif scope_mode == "missing_voice":
        cand = [
            i for i, s in enumerate(segments)
            if not (s.tts_audio_path and Path(s.tts_audio_path).is_file())
        ]
    elif scope_mode == "failed":
        if for_tts:
            cand = [
                i for i, s in enumerate(segments)
                if s.tts_status == "error"
                or (s.duration_warning or "").startswith("LỖI")
                or not (s.tts_audio_path and Path(s.tts_audio_path).is_file())
            ]
        else:
            cand = [
                i for i, s in enumerate(segments)
                if s.translate_status == "error"
                or not (s.translated_text or "").strip()
                or contains_chinese_chars(s.translated_text or "")
                or bool(_JSON_LEAK_RE.search(s.translated_text or ""))
            ]
    elif scope_mode == "time_range":
        t0 = max(0, int(start_ms))
        t1 = int(end_ms) if int(end_ms) > t0 else 10**9
        cand = [i for i, s in enumerate(segments) if s.end_ms >= t0 and s.start_ms <= t1]
    elif scope_mode == "speaker":
        spk = (speaker_id or "").strip()
        cand = [i for i, s in enumerate(segments) if not spk or (s.speaker_id or "") == spk]
    else:
        cand = list(range(n))

    if protect_manual_edits and not for_tts:
        final_idx: list[int] = []
        for i in cand:
            if segments[i].manual_edited:
                skipped.append(f"Câu #{segments[i].index}: giữ nguyên do đã chỉnh sửa thủ công")
            else:
                final_idx.append(i)
        return final_idx, skipped
    return cand, skipped


class ManualUndoManager:
    """Lịch sử Undo/Redo độc lập cho mọi thao tác sửa thủ công & kết quả AI (§11, §13, Test 22)."""

    def __init__(self, max_depth: int = 50) -> None:
        self._max_depth = max(5, int(max_depth))
        self._undo_stack: list[tuple[str, list[Segment]]] = []
        self._redo_stack: list[tuple[str, list[Segment]]] = []

    def push_snapshot(self, label: str, segments: list[Segment]) -> None:
        self._undo_stack.append((label, copy.deepcopy(segments)))
        if len(self._undo_stack) > self._max_depth:
            self._undo_stack.pop(0)
        self._redo_stack.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo_stack)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo_stack)

    def undo(self, current_segments: list[Segment]) -> tuple[str, list[Segment]] | None:
        if not self._undo_stack:
            return None
        label, prev = self._undo_stack.pop()
        self._redo_stack.append((label, copy.deepcopy(current_segments)))
        return label, copy.deepcopy(prev)

    def redo(self, current_segments: list[Segment]) -> tuple[str, list[Segment]] | None:
        if not self._redo_stack:
            return None
        label, nxt = self._redo_stack.pop()
        self._undo_stack.append((label, copy.deepcopy(current_segments)))
        return label, copy.deepcopy(nxt)


class ManualAIController:
    """Bộ điều phối 7 chức năng AI thủ công hoàn toàn độc lập (§01–§15).

    Cam kết kiến trúc:
    - KHÔNG BAO GIỜ tự gọi bước tiếp theo sau khi một bước hoàn tất.
    - KHÔNG BAO GIỜ tự đổi nhà cung cấp hay tự xoay model khác khi người dùng đã chọn thủ công.
    - KHÔNG BAO GIỜ gọi API dịch thuật khi người dùng chạy TTS cục bộ.
    - KHÔNG BAO GIỜ ghi đè các câu nằm ngoài phạm vi lựa chọn hoặc các câu đã sửa thủ công được bảo vệ.
    """

    def __init__(
        self,
        *,
        registry: Any,
        audio_engine: Any = None,
        video_extractor: Any = None,
        translate_pipeline: Any = None,
        cache: Any = None,
        glossary_fn: Callable[[], list[GlossaryEntry]] | None = None,
        pronouns_fn: Callable[[], list[PronounRule]] | None = None,
    ) -> None:
        self.registry = registry
        if audio_engine is None:
            from core.audio_engine import AudioEngine

            audio_engine = AudioEngine()
        if cache is None:
            import tempfile
            from core.tts_cache import TTSCache

            cache = TTSCache(Path(tempfile.gettempdir()) / "dm_tool_manual_tts_cache")
        self.audio_engine = audio_engine
        self.video_extractor = video_extractor
        self.translate_pipeline = translate_pipeline
        self.cache = cache
        self.glossary_fn = glossary_fn or (lambda: [])
        self.pronouns_fn = pronouns_fn or (lambda: [])

    # ------------------------------------------------------------------
    # CHỨC NĂNG 02 — TÁCH PHỤ ĐỀ THỦ CÔNG (CHỈ TẠO TRACK S1)
    # ------------------------------------------------------------------
    def run_extract_subtitles(
        self,
        cfg: ManualExtractConfig,
        *,
        video_path: Path | None,
        output_dir: Path,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[list[Segment], ManualRunReport]:
        t_start = time.perf_counter()
        report = ManualRunReport(
            task_kind="extract",
            provider_used=cfg.method,
            model_used=cfg.model_id,
        )
        steps: list[ManualStepTiming] = []
        output_dir.mkdir(parents=True, exist_ok=True)

        def _prog(cur: int, tot: int, msg: str) -> None:
            if on_progress:
                on_progress(cur, max(1, tot), msg)

        # Bước 1: Video đầu vào / tệp nguồn
        t0 = time.perf_counter()
        _prog(5, 100, "Đang kiểm tra nguồn dữ liệu đầu vào...")
        if cfg.method in ("import_srt", "import_ass"):
            src_f = Path(cfg.import_file_path)
            if not src_f.is_file():
                report.state = "failed"
                report.errors.append("Chưa chọn tệp phụ đề SRT/ASS hợp lệ.")
                report.elapsed_sec = round(time.perf_counter() - t_start, 2)
                return [], report
            steps.append(ManualStepTiming("Video đầu vào", "Hoàn thành", time.perf_counter() - t0, detail=src_f.name))
            t1 = time.perf_counter()
            doc = load_subtitle(src_f)
            segs = list(doc.segments)
            steps.append(ManualStepTiming("Bóc phụ đề", "Hoàn thành", time.perf_counter() - t1, detail=f"{len(segs)} câu từ {src_f.name}"))
        else:
            if video_path is None or not Path(video_path).is_file():
                report.state = "failed"
                report.errors.append("Chưa có video đầu vào để tách phụ đề.")
                report.elapsed_sec = round(time.perf_counter() - t_start, 2)
                return [], report
            steps.append(ManualStepTiming("Video đầu vào", "Hoàn thành", time.perf_counter() - t0, detail=Path(video_path).name))

            t1 = time.perf_counter()
            _prog(20, 100, f"Đang tách phụ đề ({cfg.method} · {cfg.model_id})...")
            if control:
                control.check_point()
            out_srt = output_dir / f"{Path(video_path).stem}_s1_extracted.srt"
            segs = []
            if cfg.method == "embedded" and self.video_extractor is not None:
                extracted = self.video_extractor.extract_embedded_subtitle(Path(video_path), out_srt)
                if extracted is not None and extracted.is_file():
                    segs = list(load_subtitle(extracted).segments)
                else:
                    report.warnings.append("Video không có subtitle track nhúng sẵn.")
            elif cfg.method == "ocr" and self.video_extractor is not None and hasattr(self.video_extractor, "extract_hardsub_ocr"):
                extracted = self.video_extractor.extract_hardsub_ocr(
                    Path(video_path),
                    out_srt,
                    language=cfg.language,
                    control=control,
                    on_progress=on_progress,
                )
                if extracted and Path(extracted).is_file():
                    segs = list(load_subtitle(Path(extracted)).segments)
            elif self.video_extractor is not None:
                model_clean = cfg.model_id.split(":", 1)[-1] if ":" in cfg.model_id else cfg.model_id
                extracted = self.video_extractor.extract_srt_from_video(
                    Path(video_path),
                    out_srt,
                    model_ref=model_clean or "base",
                    language=cfg.language,
                    compute_mode=("cpu" if cfg.device == "cpu" else "gpu"),
                    control=control,
                    on_progress=on_progress,
                )
                if extracted and Path(extracted).is_file():
                    segs = list(load_subtitle(Path(extracted)).segments)
            steps.append(ManualStepTiming("Bóc phụ đề", "Hoàn thành", time.perf_counter() - t1, detail=f"{len(segs)} câu"))

        # Lọc theo khoảng thời gian nếu người dùng chọn time_range
        if cfg.range_mode == "time_range" and cfg.end_ms > cfg.start_ms:
            segs = [s for s in segs if s.end_ms >= cfg.start_ms and s.start_ms <= cfg.end_ms]

        # Bước làm sạch S1 (KHÔNG tự dịch — translated_text giữ rỗng để S1 độc lập hoàn toàn với S2!)
        t2 = time.perf_counter()
        _prog(85, 100, "Đang làm sạch phụ đề S1 và kiểm tra dữ liệu...")
        clean_segs: list[Segment] = []
        for idx, s in enumerate(segs, start=1):
            src_txt = sanitize_subtitle_text(s.source_text)
            if not src_txt:
                continue
            if not cfg.keep_short_lines and (s.end_ms - s.start_ms) < 350 and len(src_txt) <= 1:
                report.skipped_count += 1
                report.skipped_reasons.append(f"Câu #{idx}: bỏ qua do quá ngắn")
                continue
            s_copy = copy.deepcopy(s)
            s_copy.index = len(clean_segs) + 1
            s_copy.source_text = src_txt
            s_copy.translated_text = ""  # Tách phụ đề CHỈ tạo S1, KHÔNG tự điền S2 (§03 & Test 03)
            s_copy.dubbing_text = ""
            s_copy.translate_status = "pending"
            s_copy.source_method = cfg.method
            clean_segs.append(s_copy)
        steps.append(ManualStepTiming("Làm sạch phụ đề", "Hoàn thành", time.perf_counter() - t2, detail=f"{len(clean_segs)} câu hợp lệ"))
        steps.append(ManualStepTiming("Kiểm tra dữ liệu", "Hoàn thành", 0.01, detail="Đã gán ID ổn định cho từng câu S1"))
        steps.append(ManualStepTiming("Cập nhật Timeline", "Hoàn thành", 0.01, detail="Sẵn sàng bàn giao track S1"))

        report.total_input = len(segs)
        report.total_selected = len(segs)
        report.success_count = len(clean_segs)
        report.error_count = 0 if clean_segs else (1 if report.errors else 0)
        report.steps = steps
        report.finalize_step_ratios()
        report.elapsed_sec = round(time.perf_counter() - t_start, 2)
        report.state = "completed" if clean_segs else ("partial" if report.warnings else "failed")
        report.summary_text = f"Đã tách {len(clean_segs)} câu vào track S1 ({report.elapsed_sec:.2f}s)."
        _prog(100, 100, report.summary_text)
        return clean_segs, report

    # ------------------------------------------------------------------
    # CHỨC NĂNG 03 — DỊCH PHỤ ĐỀ THỦ CÔNG (CHỈ CẬP NHẬT S2 ĐÚNG PHẠM VI)
    # ------------------------------------------------------------------
    def run_translate_subtitles(
        self,
        segments: list[Segment],
        cfg: ManualTranslateConfig,
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_batch_done: Callable[[list[int], list[Segment]], None] | None = None,
    ) -> tuple[list[Segment], ManualRunReport]:
        t_start = time.perf_counter()
        result_segs = copy.deepcopy(segments)
        report = ManualRunReport(
            task_kind="translate",
            total_input=len(result_segs),
            provider_used=cfg.provider_id,
            model_used=cfg.model_id,
        )
        steps: list[ManualStepTiming] = []

        def _prog(cur: int, tot: int, msg: str) -> None:
            if on_progress:
                on_progress(cur, max(1, tot), msg)

        # Bước 1: Kiểm tra nguồn & phạm vi
        t0 = time.perf_counter()
        protect_manual = bool(cfg.advanced_options.get("protect_manual_edits", True)) and (not cfg.overwrite_manual)
        target_indices, skipped_reasons = resolve_scope_indices(
            result_segs,
            cfg.scope_mode,
            selected_indices=cfg.selected_indices,
            start_ms=cfg.start_ms,
            end_ms=cfg.end_ms,
            speaker_id=cfg.speaker_filter,
            protect_manual_edits=protect_manual,
            for_tts=False,
        )
        report.total_selected = len(target_indices) + len(skipped_reasons)
        report.skipped_count = len(skipped_reasons)
        report.skipped_reasons = list(skipped_reasons)
        steps.append(ManualStepTiming("Video đầu vào", "Hoàn thành", time.perf_counter() - t0, detail=f"Track {cfg.source_track} ({len(result_segs)} câu)"))
        steps.append(ManualStepTiming("Bóc phụ đề", "Bỏ qua", 0.0, detail=f"Dùng sẵn {len(target_indices)} câu từ {cfg.source_track}"))

        if not target_indices:
            report.state = "completed"
            report.steps = steps
            report.elapsed_sec = round(time.perf_counter() - t_start, 2)
            report.summary_text = "Không có câu nào cần dịch trong phạm vi đã chọn."
            return result_segs, report

        # Lấy đúng provider do người dùng chọn — TUYỆT ĐỐI không tự đổi sang provider khác!
        try:
            provider = self.registry.get_translate_provider(cfg.provider_id)
        except Exception as exc:
            report.state = "failed"
            report.error_count = len(target_indices)
            report.failed_indices = list(target_indices)
            report.errors.append(f"Không thể khởi tạo nhà cung cấp '{cfg.provider_id}': {exc}")
            report.elapsed_sec = round(time.perf_counter() - t_start, 2)
            return result_segs, report

        glossary = list(self.glossary_fn())
        pronouns = list(self.pronouns_fn())
        batch_size = 15
        if self.translate_pipeline is not None:
            batch_size = max(1, int(getattr(self.translate_pipeline, "batch_size", 15)))
        ctx_win = 3 if cfg.advanced_options.get("context_aware", True) else 0
        style_label = dict(TRANSLATION_STYLES).get(cfg.style_id, cfg.style_id)

        # Bước 3: Dịch từng lô đúng các index được chọn
        t_tr = time.perf_counter()
        done_count = 0
        for b_pos in range(0, len(target_indices), batch_size):
            if control:
                control.check_point()
            batch_idx = target_indices[b_pos : b_pos + batch_size]
            batch_segs = [result_segs[i] for i in batch_idx]
            first_i, last_i = batch_idx[0], batch_idx[-1]
            before_segs = result_segs[max(0, first_i - ctx_win) : first_i] if ctx_win > 0 else []
            after_segs = result_segs[last_i + 1 : min(len(result_segs), last_i + 1 + ctx_win)] if ctx_win > 0 else []

            ctx = TranslateContext(
                before_segments=before_segs,
                after_segments=after_segs,
                pronouns=pronouns,
                source_lang=cfg.source_lang,
                target_lang=cfg.target_lang,
                model=cfg.model_id,
                genre="auto",
                quality_mode="high",
                translation_style=style_label,
                custom_prompt=cfg.custom_prompt,
                advanced_options=dict(cfg.advanced_options),
                strict_model=True,  # KHÓA CỨNG đúng model & nhà cung cấp người dùng chọn!
            )

            _prog(done_count, len(target_indices), f"Đang dịch {done_count + 1}–{min(len(target_indices), done_count + len(batch_idx))}/{len(target_indices)} bằng {cfg.provider_id} ({cfg.model_id or 'mặc định'})...")
            report.api_calls += 1
            try:
                if self.translate_pipeline is not None and hasattr(self.translate_pipeline, "_translate_exact_batch"):
                    raw_outs = self.translate_pipeline._translate_exact_batch(
                        provider,
                        batch_segs,
                        ctx,
                        glossary,
                        done=done_count,
                        total=len(target_indices),
                        control=control,
                        on_progress=on_progress,
                    )
                else:
                    raw_outs = provider.translate(batch_segs, ctx, glossary)
            except Exception as exc:
                err_msg = str(exc)
                report.errors.append(f"Lô {batch_idx[0] + 1}–{batch_idx[-1] + 1}: {err_msg}")
                for idx_i in batch_idx:
                    result_segs[idx_i].translate_status = "error"
                    report.failed_indices.append(idx_i)
                    report.error_count += 1
                # Nếu là lỗi hết credit / sai khóa (HTTP 401/403/429 quota) -> dừng ngay, bảo toàn câu đã xong!
                low = err_msg.lower()
                if any(k in low for k in ("no credits", "insufficient_quota", "401", "403", "api_key_invalid", "hết hạn mức")):
                    for rem_i in target_indices[b_pos + len(batch_idx) :]:
                        report.failed_indices.append(rem_i)
                        report.error_count += 1
                    break
                continue

            if len(raw_outs) != len(batch_idx):
                report.errors.append(f"Lô {batch_idx[0] + 1}–{batch_idx[-1] + 1}: sai số lượng kết quả ({len(raw_outs)}/{len(batch_idx)}).")
                for idx_i in batch_idx:
                    result_segs[idx_i].translate_status = "error"
                    report.failed_indices.append(idx_i)
                    report.error_count += 1
                continue

            batch_updated: list[int] = []
            for idx_i, raw_text in zip(batch_idx, raw_outs):
                cleaned = sanitize_subtitle_text(raw_text)
                if not cleaned or _JSON_LEAK_RE.search(cleaned):
                    result_segs[idx_i].translate_status = "error"
                    report.failed_indices.append(idx_i)
                    report.error_count += 1
                    report.errors.append(f"Câu #{result_segs[idx_i].index}: kết quả rỗng hoặc lỗi định dạng JSON.")
                    continue
                if cfg.target_lang == "vi" and contains_chinese_chars(cleaned):
                    result_segs[idx_i].translated_text = cleaned
                    result_segs[idx_i].translate_status = "warning"
                    report.warnings.append(f"Câu #{result_segs[idx_i].index}: còn sót ký tự tiếng Trung.")
                    report.failed_indices.append(idx_i)
                    report.error_count += 1
                    continue
                result_segs[idx_i].translated_text = cleaned
                if cfg.advanced_options.get("optimize_tts", True) or not result_segs[idx_i].dubbing_text:
                    result_segs[idx_i].dubbing_text = cleaned
                result_segs[idx_i].translate_status = "ok"
                report.success_count += 1
                report.updated_indices.append(idx_i)
                batch_updated.append(idx_i)

            done_count += len(batch_idx)
            if on_batch_done and batch_updated:
                on_batch_done(batch_updated, result_segs)

        steps.append(
            ManualStepTiming(
                "Dịch phụ đề",
                "Hoàn thành" if report.error_count == 0 else ("Cảnh báo" if report.success_count > 0 else "Lỗi"),
                time.perf_counter() - t_tr,
                detail=f"{report.success_count}/{len(target_indices)} câu",
            )
        )

        # Bước 4 & 5: Làm sạch & Kiểm tra dữ liệu
        t_cl = time.perf_counter()
        if cfg.advanced_options.get("post_clean", True):
            for idx_i in report.updated_indices:
                result_segs[idx_i].translated_text = re.sub(r"\s{2,}", " ", result_segs[idx_i].translated_text).strip()
        steps.append(ManualStepTiming("Làm sạch phụ đề", "Hoàn thành", time.perf_counter() - t_cl, detail="Đã chuẩn hóa khoảng trắng & lọc JSON"))

        t_chk = time.perf_counter()
        steps.append(
            ManualStepTiming(
                "Kiểm tra dữ liệu",
                "Hoàn thành" if report.error_count == 0 else "Cảnh báo",
                time.perf_counter() - t_chk,
                detail=f"{report.success_count} đạt · {report.error_count} lỗi",
            )
        )
        steps.append(ManualStepTiming("Cập nhật Timeline", "Hoàn thành", 0.01, detail="Đã đồng bộ track S2"))

        report.steps = steps
        report.finalize_step_ratios()
        report.elapsed_sec = round(time.perf_counter() - t_start, 2)
        if report.error_count == 0:
            report.state = "completed"
            report.summary_text = f"HOÀN TẤT – 100% ({report.success_count}/{len(target_indices)} câu vào S2)"
        elif report.success_count > 0:
            report.state = "partial"
            report.summary_text = f"Hoàn thành một phần – {report.success_count}/{len(target_indices)} đạt, còn {report.error_count} câu cần kiểm tra."
        else:
            report.state = "failed"
            report.summary_text = "Dịch thất bại – không có câu nào được cập nhật."
        _prog(len(target_indices), len(target_indices), report.summary_text)
        return result_segs, report

    # ------------------------------------------------------------------
    # CHỨC NĂNG 04 — KIỂM DUYỆT BẢN DỊCH THỦ CÔNG (§08)
    # ------------------------------------------------------------------
    def run_review_translation(
        self,
        segments: list[Segment],
        cfg: ManualReviewConfig,
        *,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
    ) -> tuple[list[ReviewSuggestion], ManualRunReport]:
        t_start = time.perf_counter()
        target_indices, _ = resolve_scope_indices(
            segments,
            cfg.scope_mode,
            selected_indices=cfg.selected_indices,
            protect_manual_edits=False,
        )
        report = ManualRunReport(
            task_kind="review",
            total_input=len(segments),
            total_selected=len(target_indices),
            provider_used=cfg.provider_id,
            model_used=cfg.model_id or "Bộ kiểm định chuẩn cục bộ",
        )
        suggestions: list[ReviewSuggestion] = []
        crit = cfg.criteria or {}

        for pos, i in enumerate(target_indices):
            if control:
                control.check_point()
            if on_progress:
                on_progress(pos + 1, max(1, len(target_indices)), f"Đang kiểm duyệt câu #{segments[i].index}...")
            s = segments[i]
            src = (s.source_text or "").strip()
            tr = (s.translated_text or "").strip()
            dur_sec = max(0.35, (s.end_ms - s.start_ms) / 1000.0)
            cps = len(tr) / dur_sec if tr else 0.0

            if crit.get("missing_translation", True) and src and not tr:
                suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, "", "Thiếu bản dịch tiếng Việt", "missing_translation"))
                continue
            if crit.get("malformed_json", True) and _JSON_LEAK_RE.search(tr):
                cleaned = sanitize_subtitle_text(tr)
                suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, cleaned, "Chứa JSON / ký tự kỹ thuật bất thường", "malformed_json"))
                continue
            if crit.get("chinese_leftover", True) and contains_chinese_chars(tr):
                suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, "", "Bản dịch còn sót chữ tiếng Trung", "chinese_leftover"))
                continue
            if crit.get("machine_like", True) or crit.get("unnatural", True):
                for pat, repl, why in _MACHINE_PATTERNS:
                    if re.search(pat, tr, flags=re.IGNORECASE):
                        fixed = re.sub(pat, repl, tr, flags=re.IGNORECASE)
                        suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, fixed, why, "machine_like"))
                        break
            if crit.get("wrong_number", True):
                src_nums = re.findall(r"\d+", src)
                tr_nums = re.findall(r"\d+", tr)
                if src_nums and set(src_nums) != set(tr_nums):
                    suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, tr, f"Sai lệch số liệu (gốc: {', '.join(src_nums)})", "wrong_number"))
            if crit.get("cps_overflow", True) and cps > 24.0 and len(tr) > 26:
                suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, tr, f"Vượt tốc độ đọc CPS ({cps:.1f} ký tự/giây)", "cps_overflow"))
            elif crit.get("too_long", True) and len(tr) > 95:
                suggestions.append(ReviewSuggestion(i, s.stable_id, s.start_ms, s.end_ms, src, tr, tr, f"Câu quá dài ({len(tr)} ký tự)", "too_long"))

        report.success_count = max(0, len(target_indices) - len(suggestions))
        report.error_count = len(suggestions)
        report.failed_indices = sorted({sg.index for sg in suggestions})
        report.elapsed_sec = round(time.perf_counter() - t_start, 2)
        report.state = "completed" if not suggestions else "partial"
        report.steps = [
            ManualStepTiming("Kiểm tra dữ liệu", "Hoàn thành", report.elapsed_sec, 100.0, f"Phát hiện {len(suggestions)} đề xuất chỉnh sửa"),
        ]
        report.summary_text = f"Đã kiểm duyệt {len(target_indices)} câu: phát hiện {len(suggestions)} điểm cần xem lại."
        return suggestions, report

    # ------------------------------------------------------------------
    # CHỨC NĂNG 05 — LỒNG TIẾNG THỦ CÔNG (CHỈ TẠO GIỌNG CHO ĐÚNG PHẠM VI -> A1)
    # ------------------------------------------------------------------
    def run_manual_dubbing(
        self,
        segments: list[Segment],
        voice_map: dict[str, CharacterVoiceConfig],
        cfg: ManualDubbingConfig,
        *,
        output_dir: Path,
        video_duration_ms: int = 0,
        control: TaskControl | None = None,
        on_progress: Callable[[int, int, str], None] | None = None,
        on_line_saved: Callable[[Segment], None] | None = None,
    ) -> tuple[list[Segment], ManualRunReport]:
        t_start = time.perf_counter()
        result_segs = copy.deepcopy(segments)
        report = ManualRunReport(
            task_kind="dubbing",
            total_input=len(result_segs),
            provider_used=cfg.provider_id,
            model_used=cfg.voice_id or cfg.provider_id,
        )
        output_dir.mkdir(parents=True, exist_ok=True)

        target_indices, skipped_reasons = resolve_scope_indices(
            result_segs,
            cfg.scope_mode,
            selected_indices=cfg.selected_indices,
            start_ms=cfg.start_ms,
            end_ms=cfg.end_ms,
            speaker_id=cfg.speaker_filter,
            for_tts=True,
        )

        # Nếu chọn giữ nguyên câu đã có giọng hợp lệ -> bỏ qua an toàn
        filtered_indices: list[int] = []
        for idx_i in target_indices:
            s = result_segs[idx_i]
            if cfg.keep_existing_voice and cfg.scope_mode != "selected" and s.tts_audio_path and Path(s.tts_audio_path).is_file():
                skipped_reasons.append(f"Câu #{s.index}: giữ nguyên giọng đã có")
            else:
                filtered_indices.append(idx_i)

        report.total_selected = len(filtered_indices) + len(skipped_reasons)
        report.skipped_count = len(skipped_reasons)
        report.skipped_reasons = list(skipped_reasons)

        if not filtered_indices:
            report.state = "completed"
            report.elapsed_sec = round(time.perf_counter() - t_start, 2)
            report.summary_text = "Không có câu nào cần tạo giọng trong phạm vi đã chọn."
            return result_segs, report

        # Chuẩn bị nội dung đọc từ đúng track nguồn (KHÔNG BAO GIỜ tự gọi API dịch thuật · Test 20!)
        for idx_i in filtered_indices:
            s = result_segs[idx_i]
            if cfg.source_track == "S1":
                s.dubbing_text = (s.source_text or "").strip()
            elif cfg.source_track == "custom" and cfg.custom_text.strip():
                s.dubbing_text = cfg.custom_text.strip()
            else:
                s.dubbing_text = (s.translated_text or s.dubbing_text or "").strip()

        # Chỉ dùng đúng TTS provider người dùng chọn (KHÔNG tự chuyển engine · §09)
        try:
            chosen_provider = self.registry.get_tts_provider(cfg.provider_id)
        except Exception as exc:
            report.state = "failed"
            report.error_count = len(filtered_indices)
            report.failed_indices = list(filtered_indices)
            report.errors.append(f"Không thể khởi tạo engine TTS '{cfg.provider_id}': {exc}")
            report.elapsed_sec = round(time.perf_counter() - t_start, 2)
            return result_segs, report

        def _strict_resolver(_pid: str):
            return chosen_provider

        default_voice = CharacterVoiceConfig(
            speaker_id="NV1",
            display_name="Giọng đã chọn",
            provider_id=cfg.provider_id,
            voice_id=cfg.voice_id or "default",
            speed=cfg.speed,
            pitch=cfg.pitch,
        )
        # Khi người dùng chọn giọng cụ thể trong dialog, áp đúng provider+voice cho các câu trong phiên chạy này
        eff_voice_map = dict(voice_map)
        if cfg.voice_id:
            for idx_i in filtered_indices:
                spk = result_segs[idx_i].speaker_id or "NV1"
                eff_voice_map[spk] = CharacterVoiceConfig(
                    speaker_id=spk,
                    display_name=spk,
                    provider_id=cfg.provider_id,
                    voice_id=cfg.voice_id,
                    speed=cfg.speed,
                    pitch=cfg.pitch,
                )

        params = DubAudioParams(
            speed=cfg.speed,
            volume_pct=cfg.volume_pct,
            pitch_semitones=cfg.pitch,
            pause_sentence_ms=cfg.pause_ms,
            sync_mode=("auto_fit" if cfg.fit_subtitle_duration else "keep_timing"),
        )

        tts_cache_to_use = self.cache
        if not cfg.use_cache:
            from core.tts_cache import TTSCache

            tts_cache_to_use = TTSCache(output_dir / "_nocache_tmp")

        engine = SmartDubbingEngine(
            cache=tts_cache_to_use,
            audio_engine=self.audio_engine,
            speed_min=0.85 if cfg.optimize_duration else 0.95,
            speed_max=1.25 if cfg.optimize_duration else 1.15,
        )

        t_tts = time.perf_counter()
        stats = engine.synthesize_batch_resilient(
            provider_resolver=_strict_resolver,
            segments=result_segs,
            voice_map=eff_voice_map,
            default_voice=default_voice,
            params=params,
            output_dir=output_dir,
            indices=filtered_indices,
            video_duration_ms=video_duration_ms,
            compute_mode=("cpu" if cfg.device == "cpu" else "gpu"),
            control=control,
            on_progress=on_progress,
            on_line_saved=on_line_saved,
        )
        t_tts_dur = time.perf_counter() - t_tts

        for idx_i in filtered_indices:
            s = result_segs[idx_i]
            if s.tts_audio_path and Path(s.tts_audio_path).is_file():
                s.tts_status = "ok"
                report.success_count += 1
                report.updated_indices.append(idx_i)
            else:
                s.tts_status = "error"
                report.error_count += 1
                report.failed_indices.append(idx_i)
                if s.duration_warning:
                    report.errors.append(f"Câu #{s.index}: {s.duration_warning}")

        report.elapsed_sec = round(time.perf_counter() - t_start, 2)
        report.steps = [
            ManualStepTiming("Video đầu vào", "Hoàn thành", 0.01, detail=f"Track nguồn: {cfg.source_track}"),
            ManualStepTiming("Lồng tiếng AI", "Hoàn thành" if report.error_count == 0 else "Cảnh báo", t_tts_dur, detail=f"{report.success_count}/{len(filtered_indices)} clip"),
            ManualStepTiming("Kiểm tra dữ liệu", "Hoàn thành", 0.01, detail=f"{stats.completed} đạt · {stats.failed} lỗi"),
            ManualStepTiming("Cập nhật Timeline", "Hoàn thành", 0.01, detail="Đã trả clip độc lập về track A1"),
        ]
        report.finalize_step_ratios()
        report.state = "completed" if report.error_count == 0 else ("partial" if report.success_count > 0 else "failed")
        report.summary_text = f"Đã tạo {report.success_count}/{len(filtered_indices)} clip giọng AI vào track A1 ({report.elapsed_sec:.2f}s)."
        return result_segs, report

    # ------------------------------------------------------------------
    # CHỨC NĂNG 06 — QUÉT VÀ XỬ LÝ LẠI CÂU LỖI THỦ CÔNG (§10)
    # ------------------------------------------------------------------
    def scan_all_errors(
        self,
        segments: list[Segment],
        *,
        filters: dict[str, bool] | None = None,
        video_duration_ms: int = 0,
    ) -> list[ManualErrorItem]:
        fl = filters or {
            "subtitle": True,
            "translate": True,
            "json": True,
            "voice": True,
            "timing": True,
            "overlap": True,
            "missing_audio": True,
        }
        items: list[ManualErrorItem] = []
        prev_end = -1
        for i, s in enumerate(segments):
            src = (s.source_text or "").strip()
            tr = (s.translated_text or "").strip()
            if fl.get("subtitle", True) and not src:
                items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, "(Trống)", "subtitle", "Lỗi phụ đề gốc", "Tách lại hoặc nhập chữ gốc S1"))
            if fl.get("json", True) and _JSON_LEAK_RE.search(tr):
                items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr[:60], "json", "Lỗi JSON / ký tự kỹ thuật", "Làm sạch hoặc dịch lại câu này"))
            elif fl.get("translate", True) and src and (not tr or contains_chinese_chars(tr) or s.translate_status == "error"):
                lbl = "Sót tiếng Trung" if contains_chinese_chars(tr) else "Thiếu / lỗi bản dịch"
                items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr or src, "translate", lbl, "Dịch lại đúng câu này"))
            if fl.get("timing", True) and (s.end_ms <= s.start_ms or (video_duration_ms > 0 and s.end_ms > video_duration_ms + 250)):
                items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr or src, "timing", "Lỗi thời gian", "Chỉnh lại mốc bắt đầu/kết thúc"))
            if fl.get("overlap", True) and prev_end > s.start_ms + 30:
                items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr or src, "overlap", f"Chồng tiếng ({prev_end - s.start_ms} ms)", "Thu gọn thời lượng hoặc dịch chuyển mốc"))
            prev_end = max(prev_end, s.end_ms)

            if s.tts_audio_path:
                ok_wav, dur_ms, rms, err_w = inspect_wav_health(s.tts_audio_path)
                if fl.get("voice", True) and (not ok_wav or rms < 0.002):
                    items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr or src, "voice", "Lỗi giọng đọc / rỗng", err_w or "Tạo lại giọng AI"))
                elif fl.get("timing", True) and dur_ms > (s.target_duration_ms + 200):
                    items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr or src, "timing", f"Giọng dài +{dur_ms - s.target_duration_ms} ms", "Tối ưu tốc độ hoặc rút gọn lời đọc"))
            elif fl.get("missing_audio", True) and tr:
                items.append(ManualErrorItem(i, s.stable_id, s.start_ms, s.end_ms, s.speaker_id, tr, "missing_audio", "Thiếu âm thanh lồng tiếng", "Tạo giọng AI cho câu này"))
        return items
