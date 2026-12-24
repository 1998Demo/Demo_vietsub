from __future__ import annotations

import copy
import json
import re
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from core.models import GlossaryEntry, PronounRule, Segment, SubtitleDocument
from core.subtitle_io import detect_text_encoding, export_subtitle, load_subtitle
from core.task_queue import TaskCancelledError, TaskControl
from core.translate_pipeline import TranslatePipeline

# ==============================================================================
# 1. DANH MỤC 21 NGÔN NGỮ ĐÍCH & 20 NGỮ CẢNH AI CHUYÊN NGHIỆP
# ==============================================================================
TARGET_LANGUAGES: tuple[dict[str, str], ...] = (
    {"code": "vi", "name": "Tiếng Việt", "region": "sea", "popular": "1", "folder": "Vietnamese"},
    {"code": "en", "name": "Tiếng Anh", "region": "eu", "popular": "1", "folder": "English"},
    {"code": "zh-CN", "name": "Tiếng Trung giản thể", "region": "asia", "popular": "1", "folder": "Chinese_Simplified"},
    {"code": "zh-TW", "name": "Tiếng Trung phồn thể", "region": "asia", "popular": "0", "folder": "Chinese_Traditional"},
    {"code": "yue", "name": "Tiếng Quảng Đông", "region": "asia", "popular": "0", "folder": "Cantonese"},
    {"code": "ja", "name": "Tiếng Nhật", "region": "asia", "popular": "1", "folder": "Japanese"},
    {"code": "ko", "name": "Tiếng Hàn", "region": "asia", "popular": "1", "folder": "Korean"},
    {"code": "th", "name": "Tiếng Thái", "region": "sea", "popular": "1", "folder": "Thai"},
    {"code": "id", "name": "Tiếng Indonesia", "region": "sea", "popular": "0", "folder": "Indonesian"},
    {"code": "ms", "name": "Tiếng Malaysia", "region": "sea", "popular": "0", "folder": "Malay"},
    {"code": "tl", "name": "Tiếng Philippines", "region": "sea", "popular": "0", "folder": "Filipino"},
    {"code": "km", "name": "Tiếng Khmer", "region": "sea", "popular": "0", "folder": "Khmer"},
    {"code": "lo", "name": "Tiếng Lào", "region": "sea", "popular": "0", "folder": "Lao"},
    {"code": "hi", "name": "Tiếng Hindi", "region": "asia", "popular": "0", "folder": "Hindi"},
    {"code": "ru", "name": "Tiếng Nga", "region": "eu", "popular": "0", "folder": "Russian"},
    {"code": "fr", "name": "Tiếng Pháp", "region": "eu", "popular": "1", "folder": "French"},
    {"code": "de", "name": "Tiếng Đức", "region": "eu", "popular": "0", "folder": "German"},
    {"code": "es", "name": "Tiếng Tây Ban Nha", "region": "eu", "popular": "1", "folder": "Spanish"},
    {"code": "pt", "name": "Tiếng Bồ Đào Nha", "region": "eu", "popular": "0", "folder": "Portuguese"},
    {"code": "it", "name": "Tiếng Ý", "region": "eu", "popular": "0", "folder": "Italian"},
    {"code": "ar", "name": "Tiếng Ả Rập", "region": "asia", "popular": "0", "folder": "Arabic"},
)

SOURCE_LANGUAGES: tuple[tuple[str, str], ...] = (
    ("auto", "Tự động nhận diện"),
    ("zh-CN", "Tiếng Trung giản thể"),
    ("zh-TW", "Tiếng Trung phồn thể"),
    ("yue", "Tiếng Quảng Đông"),
    ("en", "Tiếng Anh"),
    ("ja", "Tiếng Nhật"),
    ("ko", "Tiếng Hàn"),
    ("vi", "Tiếng Việt"),
    ("th", "Tiếng Thái"),
    ("fr", "Tiếng Pháp"),
    ("de", "Tiếng Đức"),
    ("es", "Tiếng Tây Ban Nha"),
)

TRANSLATION_CONTEXTS: tuple[tuple[str, str], ...] = (
    ("auto", "01. AI tự động phân tích và chọn thể loại"),
    ("natural", "02. Dịch tự nhiên, đời thường"),
    ("literal", "03. Dịch sát nghĩa nguyên bản"),
    ("cn_modern", "04. Phim Trung Quốc hiện đại"),
    ("cn_historical", "05. Phim cổ trang Trung Quốc"),
    ("xianxia", "06. Phim tiên hiệp, huyền huyễn"),
    ("wuxia", "07. Phim kiếm hiệp, võ thuật"),
    ("romance_ceo", "08. Phim ngôn tình, tổng tài"),
    ("family_drama", "09. Phim gia đình, tình cảm"),
    ("action", "10. Phim hành động"),
    ("horror", "11. Phim kinh dị"),
    ("animation", "12. Phim hoạt hình"),
    ("anime", "13. Anime"),
    ("movie_review", "14. Review phim"),
    ("youtube", "15. Video YouTube"),
    ("short_video", "16. Video ngắn TikTok, Reels"),
    ("documentary", "17. Phim tài liệu"),
    ("education", "18. Nội dung giáo dục"),
    ("technical", "19. Nội dung kỹ thuật"),
    ("custom", "20. Ngữ cảnh tùy chỉnh"),
)


def language_name_for(code: str) -> str:
    for item in TARGET_LANGUAGES:
        if item["code"] == code:
            return item["name"]
    return code


def language_folder_for(code: str) -> str:
    for item in TARGET_LANGUAGES:
        if item["code"] == code:
            return item["folder"]
    return code


# ==============================================================================
# 2. QUẢN LÝ PROMPT CHUYÊN NGHIỆP (KHÔNG GHI ĐÈ PROMPT NGƯỜI DÙNG KHI CẬP NHẬT)
# ==============================================================================
@dataclass
class PromptTemplate:
    id: str
    name: str
    context_code: str = "auto"
    source_language: str = "auto"
    target_language: str = "vi"
    instructions: str = (
        "Dịch phụ đề từ {source_language} sang {target_language} theo ngữ cảnh {context}. "
        "Giữ đúng sắc thái nhân vật, xưng hô nhất quán, câu gọn tự nhiên, "
        "KHÔNG thêm lời giải thích, KHÔNG thay đổi số thứ tự hay timestamp.\n"
        "Từ điển bắt buộc: {glossary}\n"
        "Nhân vật: {characters}\n"
        "Ngữ cảnh trước: {previous_context}\n"
        "Nội dung cần dịch:\n{subtitle_content}"
    )
    pronoun_rules: str = "Giữ nhất quán xưng hô theo vai vế và cảm xúc nhân vật."
    proper_noun_rules: str = "Phiên âm Hán Việt cho cổ trang/tiên hiệp; giữ nguyên tên quốc tế."
    style: str = "Tự nhiên, điện ảnh, dễ đọc phụ đề và dễ lồng tiếng."
    max_chars_per_line: int = 44
    preserve_formatting: bool = True
    is_default: bool = False
    is_builtin: bool = False


class PromptTemplateManager:
    def __init__(self, storage_path: Path | None = None) -> None:
        self.storage_path = Path(storage_path or (Path("data") / "prompts.json"))
        self._templates: list[PromptTemplate] = []
        self.reload()

    @staticmethod
    def builtin_defaults() -> list[PromptTemplate]:
        return [
            PromptTemplate(
                id="default_vi_cinema",
                name="Mặc định — Điện ảnh & Tự nhiên (VI)",
                context_code="auto",
                target_language="vi",
                is_default=True,
                is_builtin=True,
            ),
            PromptTemplate(
                id="cn_historical_vi",
                name="Cổ trang / Tiên hiệp Trung Quốc (Hán Việt)",
                context_code="cn_historical",
                source_language="zh-CN",
                target_language="vi",
                pronoun_rules="Trẫm/Bệ hạ, Tại hạ/Các hạ, Sư phụ/Đồ nhi, Huynh/Muội chuẩn cổ trang.",
                proper_noun_rules="Dịch tên nhân vật và chiêu thức sang Hán Việt chuẩn.",
                is_builtin=True,
            ),
            PromptTemplate(
                id="dubbing_optimized_vi",
                name="Tối ưu cho Lồng tiếng AI (Gọn nhịp thở)",
                context_code="natural",
                target_language="vi",
                style="Câu thoại miệng tự nhiên, độ dài khớp thời lượng đọc, không văn viết rườm rà.",
                max_chars_per_line=38,
                is_builtin=True,
            ),
        ]

    def reload(self) -> None:
        if self.storage_path.is_file():
            try:
                raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
                self._templates = [PromptTemplate(**item) for item in raw if isinstance(item, dict)]
                if self._templates:
                    return
            except Exception:
                pass
        self._templates = self.builtin_defaults()

    def save(self) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_path.write_text(
            json.dumps([asdict(t) for t in self._templates], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def list_templates(self) -> list[PromptTemplate]:
        return list(self._templates)

    def upsert(self, tpl: PromptTemplate) -> PromptTemplate:
        if tpl.is_default:
            for existing in self._templates:
                existing.is_default = False
        for i, existing in enumerate(self._templates):
            if existing.id == tpl.id:
                self._templates[i] = tpl
                self.save()
                return tpl
        self._templates.append(tpl)
        self.save()
        return tpl

    def duplicate(self, tpl_id: str) -> PromptTemplate | None:
        src = next((t for t in self._templates if t.id == tpl_id), None)
        if src is None:
            return None
        dup = copy.deepcopy(src)
        dup.id = f"user_{uuid.uuid4().hex[:8]}"
        dup.name = f"{src.name} (Bản sao)"
        dup.is_default = False
        dup.is_builtin = False
        self._templates.append(dup)
        self.save()
        return dup

    def delete(self, tpl_id: str) -> bool:
        before = len(self._templates)
        self._templates = [t for t in self._templates if t.id != tpl_id or t.is_builtin]
        if len(self._templates) != before:
            self.save()
            return True
        return False

    def reset_defaults(self) -> list[PromptTemplate]:
        user_customs = [t for t in self._templates if not t.is_builtin]
        self._templates = self.builtin_defaults() + user_customs
        self.save()
        return list(self._templates)

    def render(self, tpl: PromptTemplate, **variables: str) -> str:
        safe_vars = {
            "source_language": variables.get("source_language", tpl.source_language),
            "target_language": variables.get("target_language", tpl.target_language),
            "context": variables.get("context", tpl.context_code),
            "characters": variables.get("characters", ""),
            "glossary": variables.get("glossary", ""),
            "previous_context": variables.get("previous_context", ""),
            "subtitle_content": variables.get("subtitle_content", ""),
        }
        out = tpl.instructions
        for k, v in safe_vars.items():
            out = out.replace("{" + k + "}", str(v))
        return out


# ==============================================================================
# 3. KIỂM TRA LỖI SRT (SRT VALIDATOR) & AI QC
# ==============================================================================
@dataclass
class SRTValidationIssue:
    segment_index: int
    severity: str  # "ERROR" | "WARNING"
    code: str
    message: str
    auto_fixable: bool = False


@dataclass
class SRTValidationReport:
    total_cues: int
    error_count: int
    warning_count: int
    valid_cues: int
    issues: list[SRTValidationIssue] = field(default_factory=list)


_BROKEN_TAG_RE = re.compile(r"<[^>]*$|^[^<]*>|{\\[^}]*$")
_AI_EXPLAIN_RE = re.compile(r"(dưới đây là bản dịch|here is the translation|lưu ý:|note:)", re.IGNORECASE)


def validate_srt_segments(segments: list[Segment], *, check_translation: bool = False) -> SRTValidationReport:
    """Kiểm tra toàn diện cấu trúc SRT (ID, timestamp, chồng thời gian, rỗng, độ dài, thẻ hỏng, Unicode)."""
    issues: list[SRTValidationIssue] = []
    if not segments:
        issues.append(SRTValidationIssue(0, "ERROR", "EMPTY_FILE", "Tệp phụ đề rỗng, không có câu thoại nào."))
        return SRTValidationReport(0, 1, 0, 0, issues)

    seen_ids: set[int] = set()
    bad_indices: set[int] = set()
    prev_end = -1

    for pos, seg in enumerate(segments, start=1):
        if seg.index in seen_ids:
            issues.append(SRTValidationIssue(seg.index, "ERROR", "DUPLICATE_INDEX", f"Câu #{seg.index} bị trùng số thứ tự.", True))
            bad_indices.add(seg.index)
        seen_ids.add(seg.index)

        if seg.index != pos:
            issues.append(SRTValidationIssue(seg.index, "WARNING", "SEQ_MISMATCH", f"Số thứ tự #{seg.index} lệch vị trí thực ({pos}).", True))

        if seg.start_ms < 0:
            issues.append(SRTValidationIssue(seg.index, "ERROR", "NEGATIVE_TIME", f"Câu #{seg.index} có thời điểm bắt đầu âm ({seg.start_ms}ms)."))
            bad_indices.add(seg.index)

        if seg.end_ms <= seg.start_ms:
            issues.append(SRTValidationIssue(seg.index, "ERROR", "REVERSED_TIME", f"Câu #{seg.index} có kết thúc ≤ bắt đầu ({seg.start_ms} → {seg.end_ms}ms)."))
            bad_indices.add(seg.index)

        if prev_end > 0 and seg.start_ms < prev_end:
            ov = prev_end - seg.start_ms
            issues.append(SRTValidationIssue(seg.index, "WARNING", "OVERLAP_TIME", f"Câu #{seg.index} chồng thời gian với câu trước ({ov}ms)."))
        prev_end = max(prev_end, seg.end_ms)

        src = (seg.source_text or "").strip()
        if not src:
            issues.append(SRTValidationIssue(seg.index, "ERROR", "EMPTY_TEXT", f"Câu #{seg.index} có nội dung gốc trống."))
            bad_indices.add(seg.index)
        elif "\ufffd" in src:
            issues.append(SRTValidationIssue(seg.index, "ERROR", "UNICODE_CORRUPT", f"Câu #{seg.index} chứa ký tự lỗi Unicode ()."))
            bad_indices.add(seg.index)

        dur_ms = seg.end_ms - seg.start_ms
        if dur_ms > 0 and dur_ms < 250:
            issues.append(SRTValidationIssue(seg.index, "WARNING", "TOO_SHORT", f"Câu #{seg.index} thời lượng quá ngắn ({dur_ms}ms)."))
        if len(src) > 140:
            issues.append(SRTValidationIssue(seg.index, "WARNING", "TOO_LONG", f"Câu #{seg.index} quá dài ({len(src)} ký tự)."))
        if _BROKEN_TAG_RE.search(src):
            issues.append(SRTValidationIssue(seg.index, "WARNING", "BROKEN_TAG", f"Câu #{seg.index} có thẻ định dạng chưa đóng."))

        if check_translation and not (seg.translated_text or "").strip():
            issues.append(SRTValidationIssue(seg.index, "ERROR", "MISSING_TRANSLATION", f"Câu #{seg.index} chưa có bản dịch."))
            bad_indices.add(seg.index)

    err_cnt = sum(1 for i in issues if i.severity == "ERROR")
    warn_cnt = sum(1 for i in issues if i.severity == "WARNING")
    valid_cnt = max(0, len(segments) - len(bad_indices))
    return SRTValidationReport(len(segments), err_cnt, warn_cnt, valid_cnt, issues)


@dataclass
class QCResultItem:
    segment_index: int
    severity: str  # "ERROR" | "WARNING" | "SUGGESTION"
    code: str
    original_text: str
    current_translation: str
    suggested_translation: str
    reason: str


def run_translation_qc(
    segments: list[Segment],
    glossary: list[GlossaryEntry] | None = None,
) -> list[QCResultItem]:
    """AI QC kiểm tra chất lượng bản dịch sau khi dịch (thiếu câu, quá dài so với thời lượng, lệch từ điển, rác AI)."""
    results: list[QCResultItem] = []
    gl_list = glossary or []
    for seg in segments:
        src = (seg.source_text or "").strip()
        tr = (seg.translated_text or "").strip()
        if not tr:
            results.append(
                QCResultItem(seg.index, "ERROR", "UNTRANSLATED", src, "", "", "Câu thoại chưa được dịch.")
            )
            continue

        if _AI_EXPLAIN_RE.search(tr):
            cleaned = _AI_EXPLAIN_RE.sub("", tr).strip(" :-–\n")
            results.append(
                QCResultItem(
                    seg.index,
                    "ERROR",
                    "AI_META_LEAK",
                    src,
                    tr,
                    cleaned,
                    "Bản dịch chứa lời giải thích thừa của AI ngoài nội dung thoại.",
                )
            )

        # Kiểm tra độ dài theo thời lượng (ngưỡng đọc chuẩn ~22 ký tự/giây)
        dur_sec = max(0.3, (seg.end_ms - seg.start_ms) / 1000.0)
        cps = len(tr) / dur_sec
        if cps > 28.0 and len(tr) > 35:
            results.append(
                QCResultItem(
                    seg.index,
                    "WARNING",
                    "TOO_LONG_FOR_DURATION",
                    src,
                    tr,
                    tr,
                    f"Câu dịch quá dài so với thời lượng ({cps:.1f} ký tự/giây > 28 cps), nên rút gọn để đọc/lồng tiếng khớp nhịp.",
                )
            )

        # Kiểm tra lệch từ điển AI đã khóa
        for g in gl_list:
            if g.source_term and g.source_term in src and g.target_term and g.target_term.lower() not in tr.lower():
                results.append(
                    QCResultItem(
                        seg.index,
                        "WARNING",
                        "GLOSSARY_MISMATCH",
                        src,
                        tr,
                        tr,
                        f"Lệch Từ điển AI: '{g.source_term}' cần dịch thành '{g.target_term}'.",
                    )
                )

    return results


# ==============================================================================
# 4. BỘ DỊCH HÀNG LOẠT ĐA NGÔN NGỮ (1-1, 1-N, N-1, N-N · BẢO TOÀN TIMESTAMP 100%)
# ==============================================================================
@dataclass
class SRTBatchTask:
    job_id: str
    file_id: str
    source_path: Path
    target_lang: str
    output_path: Path
    model_id: str
    provider_id: str
    status: str = "pending"  # pending | analyzing | translating | verifying | done | warning | failed | paused
    progress_pct: int = 0
    total_cues: int = 0
    error_message: str = ""
    segments: list[Segment] = field(default_factory=list)
    elapsed_sec: float = 0.0


def build_non_overwriting_output_path(
    source_path: Path,
    target_lang: str,
    *,
    output_dir: Path | None = None,
    organize_by_language: bool = False,
    fmt: str = "srt",
    bilingual: bool = False,
) -> Path:
    """Tạo đường dẫn đầu ra an toàn (VD: Video_01.vi.srt), TUYỆT ĐỐI không ghi đè file phụ đề nguồn."""
    base_dir = Path(output_dir) if output_dir else source_path.parent
    if organize_by_language:
        base_dir = base_dir / language_folder_for(target_lang)
    base_dir.mkdir(parents=True, exist_ok=True)
    suffix = f".{target_lang}.bilingual.{fmt}" if bilingual else f".{target_lang}.{fmt}"
    cand = base_dir / f"{source_path.stem}{suffix}"
    counter = 1
    while cand.resolve() == source_path.resolve() or cand.exists():
        cand = base_dir / f"{source_path.stem}.{target_lang}_{counter}.{fmt}"
        counter += 1
    return cand


def verify_timestamp_integrity(orig: list[Segment], translated: list[Segment]) -> tuple[bool, str]:
    """Bắt buộc so sánh tự động sau dịch: số câu, thứ tự ID, Start/End timestamp phải khớp 100%."""
    if len(orig) != len(translated):
        return False, f"Sai lệch số câu ({len(translated)} != {len(orig)})."
    for a, b in zip(orig, translated):
        if a.index != b.index:
            return False, f"Lệch số thứ tự câu ({b.index} != {a.index})."
        if a.start_ms != b.start_ms or a.end_ms != b.end_ms:
            return False, f"Timestamp câu #{a.index} bị thay đổi ({b.start_ms}..{b.end_ms} != {a.start_ms}..{a.end_ms})."
    return True, "OK"


class SRTBatchEngine:
    """Bộ điều phối dịch hàng loạt N file × M ngôn ngữ cô lập hoàn toàn, có checkpoint & cache."""

    def __init__(self, translate_pipeline: TranslatePipeline | None = None) -> None:
        self.pipeline = translate_pipeline or TranslatePipeline()
        self._translation_cache: dict[str, str] = {}

    def plan_tasks(
        self,
        files: list[Path],
        target_langs: list[str],
        *,
        provider_id: str,
        model_id: str,
        output_dir: Path | None = None,
        organize_by_language: bool = False,
        fmt: str = "srt",
        bilingual: bool = False,
    ) -> list[SRTBatchTask]:
        tasks: list[SRTBatchTask] = []
        for f_idx, fpath in enumerate(files, start=1):
            fid = f"F{f_idx:03d}_{fpath.stem[:16]}"
            for lang in target_langs:
                out_p = build_non_overwriting_output_path(
                    fpath,
                    lang,
                    output_dir=output_dir,
                    organize_by_language=organize_by_language,
                    fmt=fmt,
                    bilingual=bilingual,
                )
                tasks.append(
                    SRTBatchTask(
                        job_id=f"job_{uuid.uuid4().hex[:10]}",
                        file_id=fid,
                        source_path=fpath,
                        target_lang=lang,
                        output_path=out_p,
                        model_id=model_id,
                        provider_id=provider_id,
                    )
                )
        return tasks

    def run_batch(
        self,
        tasks: list[SRTBatchTask],
        *,
        provider_resolver: Callable[[str], Any],
        glossary: list[GlossaryEntry] | None = None,
        pronouns: list[PronounRule] | None = None,
        bilingual: bool = False,
        checkpoint_dir: Path | None = None,
        control: TaskControl | None = None,
        on_task_update: Callable[[int, SRTBatchTask], None] | None = None,
    ) -> list[SRTBatchTask]:
        gl = glossary or []
        pr = pronouns or []
        for idx, task in enumerate(tasks):
            if control is not None:
                control.check_point()
            t0 = time.monotonic()
            task.status = "analyzing"
            task.progress_pct = 5
            if on_task_update:
                on_task_update(idx, task)

            try:
                doc = load_subtitle(task.source_path)
                orig_snapshot = copy.deepcopy(doc.segments)
                work_segs = copy.deepcopy(doc.segments)
                task.total_cues = len(work_segs)
                if not work_segs:
                    raise ValueError("Tệp phụ đề không có câu thoại hợp lệ.")

                task.status = "translating"
                task.progress_pct = 15
                if on_task_update:
                    on_task_update(idx, task)

                prov = provider_resolver(task.provider_id)

                def _prog(cur: int, tot: int, _msg: str) -> None:
                    task.progress_pct = 15 + int(round((cur / max(1, tot)) * 75))
                    if on_task_update:
                        on_task_update(idx, task)

                def _batch_saved(_batch: list[Segment]) -> None:
                    if checkpoint_dir is not None:
                        checkpoint_dir.mkdir(parents=True, exist_ok=True)
                        cp = checkpoint_dir / f"{task.job_id}_{task.target_lang}.json"
                        cp.write_text(
                            json.dumps(
                                {
                                    "job_id": task.job_id,
                                    "source_path": str(task.source_path),
                                    "target_lang": task.target_lang,
                                    "translated_count": sum(1 for s in work_segs if (s.translated_text or "").strip()),
                                },
                                ensure_ascii=False,
                            ),
                            encoding="utf-8",
                        )

                # Tự động retry lỗi kết nối API tạm thời (tối đa 3 lần, không nuốt lỗi thật)
                last_exc: Exception | None = None
                for attempt in range(3):
                    try:
                        self.pipeline.translate_segments(
                            provider=prov,
                            segments=work_segs,
                            glossary=gl,
                            pronouns=pr,
                            target_lang=task.target_lang,
                            model=task.model_id,
                            control=control,
                            on_progress=_prog,
                            on_batch_saved=_batch_saved,
                        )
                        last_exc = None
                        break
                    except TaskCancelledError:
                        raise
                    except Exception as exc:
                        last_exc = exc
                        if attempt < 2:
                            time.sleep(0.15)
                if last_exc is not None:
                    raise last_exc

                task.status = "verifying"
                task.progress_pct = 92
                if on_task_update:
                    on_task_update(idx, task)

                ok_ts, ts_msg = verify_timestamp_integrity(orig_snapshot, work_segs)
                if not ok_ts:
                    raise RuntimeError(f"Lỗi toàn vẹn SRT sau dịch: {ts_msg}")

                out_doc = SubtitleDocument(
                    format=task.output_path.suffix.lstrip(".") or "srt",
                    source_path=str(task.source_path),
                    segments=work_segs,
                    ass_header=doc.ass_header,
                )
                export_subtitle(out_doc, task.output_path, use_translated=True, bilingual=bilingual)
                task.segments = work_segs
                task.progress_pct = 100
                task.status = "done"
                task.elapsed_sec = round(time.monotonic() - t0, 2)
            except TaskCancelledError:
                task.status = "paused"
                task.error_message = "Đã dừng theo yêu cầu người dùng."
                if on_task_update:
                    on_task_update(idx, task)
                raise
            except Exception as exc:
                task.status = "failed"
                task.error_message = str(exc)
                task.elapsed_sec = round(time.monotonic() - t0, 2)

            if on_task_update:
                on_task_update(idx, task)

        return tasks
